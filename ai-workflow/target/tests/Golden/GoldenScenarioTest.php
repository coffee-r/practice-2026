<?php

namespace Tests\Golden;

use App\Models\User;
use Illuminate\Contracts\Encryption\Encrypter;
use Illuminate\Foundation\Http\Middleware\PreventRequestForgery;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;
use PHPUnit\Framework\Attributes\DataProvider;
use Symfony\Component\HttpKernel\Exception\MethodNotAllowedHttpException;
use Symfony\Component\HttpKernel\Exception\NotFoundHttpException;
use Tests\TestCase;

/**
 * data/contracts/slices/<slice>/ のシナリオとゴールデンを PHPUnit の中で再生する（scripts/verify_slice.py の照合）。
 * HTTP サーバーを介さないので速く、Infection がこのテストで変異体を殺せる。手書きのテストは残りを殺す分だけでよい。
 * 契約の場所: 環境変数 EA_CONTRACTS_DIR、なければ target の隣の data/contracts/（コンテナでは読み取り専用でマウント）。
 * EA_GOLDEN_SLICES=S01-...,S02-... で絞る。EA_GOLDEN_REPORT=<ファイル> で結果を JSON に書く（verify_slice.py が読む）。
 * EA_GOLDEN_ACTUALS=1 なら、全シナリオの target の応答も書く（migrate.sh show）。
 * シナリオの auth: false（なし）、true（API の Basic 認証）、"session"（管理画面にログインした管理者。scripts/ea.py の http_call と同じ）。
 * session はシナリオごとにセッションを空にしてログインし直す（legacy の採取もシナリオごとにログインする）。
 * strict のシナリオがゴールデンと一致しなくても、data/contracts/golden-exemptions.json のルールに当たれば「対象外」として通す
 * （結果の exempt にルールごとに数える。決め方は scripts/ea.py の golden_exemption と同じ）。target にその URL のルートが
 * なければ（未実装）、どのルールにも当てない（未実装の 404 が「500 を 4xx で弾いた」に見えないように）。
 * 「今」は data/contracts/clock.env の日時に固定する（Carbon::setTestNow。legacy の採取は同じ日時を libfaketime で固定する）。
 * CSRF: 単体テストの実行中は Laravel が CSRF の検査を飛ばすが、ここでは HTTP と同じく検査する（DIV-S16-03 の 419 を見るため）。
 * session のシナリオは scripts/ea.py の http_call と同じくトークンを付ける。それ以外は付けない（legacy の採取と同じ）。
 */
class GoldenScenarioTest extends TestCase
{
    use RefreshDatabase;

    private const string CSRF_TOKEN = 'golden-scenario-csrf-token';

    public static function slices(): array
    {
        $dir = (getenv('EA_CONTRACTS_DIR') ?: dirname(__DIR__, 3).'/data/contracts').'/slices';
        $only = getenv('EA_GOLDEN_SLICES');
        $out = [];
        foreach (glob($dir.'/*/slice.json') ?: [] as $f) {
            $id = basename(dirname($f));
            if (str_starts_with($id, '_')) {
                continue; // _shared など、シナリオを持たない持ち主
            }
            if ($only && ! in_array($id, explode(',', $only), true)) {
                continue;
            }
            $out[$id] = [dirname($f)];
        }

        return $out;
    }

    #[DataProvider('slices')]
    public function test_scenarios_match_golden(string $sliceDir): void
    {
        $meta = json_decode(file_get_contents($sliceDir.'/slice.json'), true);
        $golden = json_decode(@file_get_contents($sliceDir.'/golden.json') ?: '{}', true)['snapshots'] ?? [];
        $divergences = json_decode(@file_get_contents($sliceDir.'/divergences.json') ?: '{}', true) ?? [];
        $volatile = $meta['volatile_fields'] ?? [];
        $rules = self::exemptions(dirname($sliceDir, 2));

        // 「今」を採取（legacy-app の FAKETIME）と同じにする。空き時間のように今に依存する応答が日付とともに古くならない
        $this->freezeClock();

        // 実サーバーと同じく CSRF を検査する（route の withoutMiddleware はクラス名で外すので、除外はそのまま効く）
        $this->app->bind(PreventRequestForgery::class, fn ($app) => new class($app, $app->make(Encrypter::class)) extends PreventRequestForgery
        {
            protected function runningUnitTests(): bool
            {
                return false;
            }
        });

        // ID をゴールデンと揃える（target の bootstrap は migrate:fresh で採番が 1 から始まる）
        foreach (DB::select("select sequencename from pg_sequences where schemaname = 'public'") as $row) {
            DB::select('select setval(?, 1, false)', [$row->sequencename]);
        }
        $this->seed();

        $failures = [];
        $loggedIn = false;
        $res = ['strict' => [0, 0], 'diverged' => [0, 0], 'pending' => 0, 'proposed' => 0, 'exempt' => [], 'failures' => []];
        foreach ($meta['scenarios'] as $sc) {
            if ($sc['mode'] === 'strict' && ! isset($golden[$sc['name']])) {
                $res['pending']++; // 未採取

                continue;
            }
            $server = ['HTTP_ACCEPT' => 'application/json'];
            $this->authenticate($sc['auth'], $loggedIn);
            if ($sc['auth'] === true) {
                $server['HTTP_AUTHORIZATION'] = 'Basic '.base64_encode('administrator:administrator');
            }
            if ($sc['auth'] === 'session') {
                $server['HTTP_X_CSRF_TOKEN'] = self::CSRF_TOKEN;
            }
            $content = null;
            if ($sc['body'] !== null) {
                $server['CONTENT_TYPE'] = 'application/json';
                $content = json_encode($sc['body']);
            }
            $response = $this->call($sc['method'], $sc['path'], [], [], [], $server, $content);
            $raw = $response->getContent();
            $body = $raw === '' ? null : (json_decode($raw, true) ?? $raw);
            $status = $response->getStatusCode();

            $actual = ['status' => $status, 'body' => $body];
            if (self::isRedirect($status)) {
                // リダイレクトはたどらず、ステータスと Location を照合する（本文は見ない。scripts/ea.py の _send と同じ形）
                $actual = ['status' => $status, 'location' => self::locationPath($response->headers->get('Location')), 'body' => null];
                $body = null;
            }
            if (getenv('EA_GOLDEN_ACTUALS')) {
                $res['actuals'][$sc['name']] = $actual; // migrate.sh show が legacy と並べる
            }
            if ($sc['mode'] === 'strict') {
                $res['strict'][1]++;
                $exp = $golden[$sc['name']];
                if (self::sameResponse($actual, $exp, $volatile)) {
                    $res['strict'][0]++;
                } elseif ($this->routeExists($sc['method'], $sc['path'])
                    && ($rule = self::exemption($rules, $sc['path'], $exp, $actual)) !== null) {
                    $res['exempt'][$rule][] = $sc['name']; // 一致しないが、人間の決めたルールで対象外
                } else {
                    $reason = "status {$exp['status']}->{$status}";
                    if ($status === $exp['status'] && self::isRedirect($status)) {
                        $reason .= ' location '.json_encode($exp['location'] ?? null, JSON_UNESCAPED_SLASHES).'->'.json_encode($actual['location'], JSON_UNESCAPED_SLASHES);
                    }
                    $failures[] = "{$sc['name']}: {$reason}";
                    $res['failures'][] = ['scenario' => $sc['name'], 'mode' => 'strict', 'reason' => $reason, 'expected' => $exp, 'actual' => $actual];
                }
            } else {
                $res['diverged'][1]++;
                $did = $sc['divergence_id'] ?? null;
                $div = $divergences[$did] ?? null;
                if (($div['decision'] ?? null) === 'proposed') {
                    $res['proposed']++;
                }
                $reason = $div === null ? "unknown divergence_id {$did}" : self::divergedReason($status, $body, $div['target_expected'] ?? []);
                if ($reason === null) {
                    $res['diverged'][0]++;
                } else {
                    $failures[] = "{$sc['name']} ({$did}) {$reason}";
                    $res['failures'][] = ['scenario' => $sc['name'], 'mode' => 'diverged', 'divergence_id' => $did, 'reason' => $reason, 'actual' => $actual];
                }
            }
        }
        self::report(basename($sliceDir), $res);
        $this->assertSame([], $failures);
    }

    // "session" ならセッションを空にして管理者でログインした状態にする。前のシナリオが session なら、ログインと
    // セッションを捨てる（legacy では session でないシナリオは cookie を送らない）。ほかのシナリオのセッションには触らない
    private function authenticate(mixed $auth, bool &$loggedIn): void
    {
        if ($auth !== true && $auth !== false && $auth !== 'session') {
            throw new \InvalidArgumentException('unknown auth '.json_encode($auth).' (false, true, "session")');
        }
        if ($loggedIn) {
            $this->app['auth']->forgetGuards();
            $this->flushSession();
            $loggedIn = false;
        }
        if ($auth === 'session') {
            $this->flushSession();
            $this->actingAs(User::query()->where('username', 'administrator')->firstOrFail());
            $this->withSession(['_token' => self::CSRF_TOKEN]);
            $loggedIn = true;
        }
    }

    /**
     * 対象外のルール（data/contracts/golden-exemptions.json。なければ空）。知らない条件を持つルールは当てない。
     *
     * @return array<string, array<string, mixed>>
     */
    private static function exemptions(string $contractsDir): array
    {
        $data = json_decode(@file_get_contents($contractsDir.'/golden-exemptions.json') ?: '{}', true) ?? [];
        $known = ['legacy_status', 'target_status', 'legacy_body_contains', 'target_body'];
        $out = [];
        foreach ($data as $id => $r) {
            $when = is_array($r) ? ($r['when'] ?? null) : null;
            if (is_array($when) && array_diff(array_keys($when), $known) === []) {
                $out[(string) $id] = $when;
            }
        }

        return $out;
    }

    /**
     * 一致しないシナリオに当たる対象外のルールの ID（なければ null）。条件は全部満たしたときだけ当たる。
     *
     * @param  array<string, array<string, mixed>>  $rules
     * @param  array<string, mixed>  $exp
     * @param  array<string, mixed>  $actual
     */
    private static function exemption(array $rules, string $path, array $exp, array $actual): ?string
    {
        foreach ($rules as $id => $w) {
            if (array_key_exists('legacy_status', $w) && ! self::statusIs($w['legacy_status'], $exp['status'], null)) {
                continue;
            }
            if (array_key_exists('target_status', $w) && ! self::statusIs($w['target_status'], $actual['status'], $exp['status'])) {
                continue;
            }
            if (array_key_exists('legacy_body_contains', $w)
                && ! (is_string($exp['body']) && str_contains($exp['body'], (string) $w['legacy_body_contains']))) {
                continue;
            }
            if (($w['target_body'] ?? null) === 'error' && ! self::isErrorBody($actual['body'], $path)) {
                continue;
            }

            return $id;
        }

        return null;
    }

    // target にその URL のルートがあるか（メソッドが違うだけならある。405 は POL-001 の対象）
    private function routeExists(string $method, string $path): bool
    {
        try {
            $this->app['router']->getRoutes()->match(Request::create($path, $method));

            return true;
        } catch (MethodNotAllowedHttpException) {
            return true;
        } catch (NotFoundHttpException) {
            return false;
        }
    }

    private static function statusIs(mixed $want, mixed $actual, mixed $legacy): bool
    {
        if ($want === 'same') {
            return $actual === $legacy;
        }
        if (is_string($want) && preg_match('/^([1-5])xx$/', $want, $m)) {
            return is_int($actual) && intdiv($actual, 100) === (int) $m[1];
        }

        return $actual === $want;
    }

    // エラー本文の形: Laravel の既定（{message} か {message, errors}。APP_DEBUG のときの exception、file、line、trace も既定の形に
    // 数える）。/api/ 以外は POL-002 の {success: false, message} も
    private static function isErrorBody(mixed $body, string $path): bool
    {
        if (! is_array($body) || array_is_list($body) || ! is_string($body['message'] ?? null)) {
            return false;
        }
        $keys = array_keys($body);
        if (array_diff($keys, ['message', 'errors', 'exception', 'file', 'line', 'trace']) === []) {
            return true;
        }
        sort($keys);

        return ! str_starts_with($path, '/api/') && $keys === ['message', 'success'] && $body['success'] === false;
    }

    // スライスごとの結果を EA_GOLDEN_REPORT の JSON に足す（データプロバイダで1スライスずつ呼ばれる）
    private static function report(string $slice, array $res): void
    {
        $path = getenv('EA_GOLDEN_REPORT');
        if (! $path) {
            return;
        }
        $all = is_file($path) ? (json_decode(file_get_contents($path), true) ?: []) : [];
        $all[$slice] = $res;
        file_put_contents($path, json_encode($all, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PARTIAL_OUTPUT_ON_ERROR));
    }

    private static function isRedirect(int $status): bool
    {
        return $status >= 300 && $status < 400;
    }

    // Location をサーバーによらない形にする: スキームとホストを外し、legacy の base_url の /index.php も外したパス（と ?クエリ）。
    // scripts/ea.py の location_path と同じ決め方
    private static function locationPath(?string $location): ?string
    {
        if ($location === null) {
            return null;
        }
        $path = parse_url($location, PHP_URL_PATH);
        $path = is_string($path) && $path !== '' ? $path : '/';
        if ($path === '/index.php' || str_starts_with($path, '/index.php/')) {
            $path = substr($path, strlen('/index.php')) ?: '/';
        }
        $query = parse_url($location, PHP_URL_QUERY);

        return is_string($query) && $query !== '' ? "{$path}?{$query}" : $path;
    }

    /**
     * strict の照合: ステータス、3xx なら Location（本文は見ない）、それ以外は本文（volatile_fields を伏せて）。
     * scripts/ea.py の same_response と同じ決め方
     *
     * @param  array<string, mixed>  $actual
     * @param  array<string, mixed>  $exp
     * @param  list<string>  $volatile
     */
    private static function sameResponse(array $actual, array $exp, array $volatile): bool
    {
        if ($actual['status'] !== $exp['status']) {
            return false;
        }
        if (is_int($exp['status']) && self::isRedirect($exp['status'])) {
            return ($actual['location'] ?? null) === ($exp['location'] ?? null);
        }

        return self::same(self::norm($actual['body'], $volatile), self::norm($exp['body'], $volatile));
    }

    private static function norm(mixed $v, array $fields): mixed
    {
        if (! is_array($v) || $fields === []) {
            return $v;
        }
        $out = [];
        foreach ($v as $k => $x) {
            $out[$k] = (is_string($k) && in_array($k, $fields, true) && is_string($x) && $x !== '') ? '<VOLATILE>' : self::norm($x, $fields);
        }

        return $out;
    }

    // Python の == に合わせる: 連想配列のキーの順序を問わず、int と float は値で比べる
    private static function same(mixed $a, mixed $b): bool
    {
        if (is_array($a) && is_array($b)) {
            if (count($a) !== count($b) || array_is_list($a) !== array_is_list($b)) {
                return false;
            }
            foreach ($a as $k => $x) {
                if (! array_key_exists($k, $b) || ! self::same($x, $b[$k])) {
                    return false;
                }
            }

            return true;
        }
        if ((is_int($a) || is_float($a)) && (is_int($b) || is_float($b))) {
            return $a == $b;
        }

        return $a === $b;
    }

    // verify_slice.py の check_diverged と同じ判定。合っていれば null、違えば理由
    private static function divergedReason(int $status, mixed $body, array $exp): ?string
    {
        if ($status !== ($exp['status'] ?? null)) {
            return 'status expected='.($exp['status'] ?? '?')." actual={$status}";
        }
        foreach (['body_contains', 'body_subset'] as $key) {
            foreach ($exp[$key] ?? [] as $k => $v) {
                if (! is_array($body) || array_is_list($body) || ! self::same($body[$k] ?? null, $v)) {
                    return "{$key} mismatch on {$k}";
                }
            }
        }
        if (isset($exp['body_first_subset'])) {
            if (! is_array($body) || ! array_is_list($body) || ! isset($body[0]) || ! is_array($body[0])) {
                return 'body_first_subset expected non-empty JSON list';
            }
            foreach ($exp['body_first_subset'] as $k => $v) {
                if (! self::same($body[0][$k] ?? null, $v)) {
                    return "body_first_subset mismatch on {$k}";
                }
            }
        }

        return null;
    }
}
