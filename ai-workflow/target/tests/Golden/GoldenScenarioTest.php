<?php

namespace Tests\Golden;

use App\Models\User;
use Database\Seeders\LegacyFixtureSeeder;
use Illuminate\Contracts\Encryption\Encrypter;
use Illuminate\Foundation\Http\Middleware\PreventRequestForgery;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Cache;
use Illuminate\Support\Facades\DB;
use PHPUnit\Framework\Attributes\DataProvider;
use Tests\TestCase;

/**
 * data/contracts/slices/<slice>/ のシナリオとゴールデンを PHPUnit の中で再生する（scripts/verify_slice.py の照合）。
 * HTTP サーバーを介さないので速く、Infection がこのテストで変異体を殺せる。手書きのテストは残りを殺す分だけでよい。
 * 契約の場所: 環境変数 EA_CONTRACTS_DIR、なければ target の隣の data/contracts/（コンテナでは読み取り専用でマウント）。
 * EA_GOLDEN_SLICES=S01-...,S02-... で絞る。EA_GOLDEN_REPORT=<ファイル> で結果を JSON に書く（verify_slice.py が読む）。
 * EA_GOLDEN_ACTUALS=1 なら、全シナリオの target の応答も書く（migrate.sh show）。
 * シナリオの auth: false（なし）、true（API の Basic 認証）、"session"（管理画面にログインした管理者。scripts/ea.py の http_call と同じ）、
 * "session:<ログイン名>"（仮想データ data/contracts/seeds/ の利用者でログインした状態。slice.json の seeds で入れた利用者）。
 * session はシナリオごとにセッションを空にしてログインし直す（legacy の採取もシナリオごとにログインする）。
 * キャッシュはシナリオごとに空にし（legacy の採取と同じ）、シナリオの cache（{"<キー>": <値>}）は、送る前に target のキャッシュ（既定のストア）に同じキーで入れる（putCache）。
 * strict のシナリオは一致か不一致だけ。現行と変えてよい違いは divergences.json に書く（diverged のシナリオ）。
 * 「今」は data/contracts/clock.env の日時に固定する（Carbon::setTestNow。legacy の採取は同じ日時を libfaketime で固定する）。
 * CSRF: 単体テストの実行中は Laravel が CSRF の検査を飛ばすが、ここでは HTTP と同じく検査する（DIV-S16-03 の 419 を見るため）。
 * session と "csrf"（ログインせずトークンだけ持つ）のシナリオは scripts/ea.py の http_call と同じくトークンを付ける。それ以外は付けない（legacy の採取と同じ）。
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
        // slice.json の seeds（data/contracts/seeds/ の仮想データ。legacy の採取にも同じものが入っている）
        if (! empty($meta['seeds'])) {
            $this->app->make(LegacyFixtureSeeder::class)->load($meta['seeds']);
        }

        $failures = [];
        $loggedIn = false;
        $res = ['strict' => [0, 0], 'diverged' => [0, 0], 'pending' => 0, 'proposed' => 0, 'failures' => []];
        foreach ($meta['scenarios'] as $sc) {
            if ($sc['mode'] === 'strict' && ! isset($golden[$sc['name']])) {
                $res['pending']++; // 未採取

                continue;
            }
            $server = ['HTTP_ACCEPT' => 'application/json'];
            $this->putCache($sc['cache'] ?? []);
            $this->authenticate($sc['auth'], $loggedIn);
            if ($sc['auth'] === true) {
                $server['HTTP_AUTHORIZATION'] = 'Basic '.base64_encode('administrator:administrator');
            }
            if (is_string($sc['auth']) && (str_starts_with($sc['auth'], 'session') || $sc['auth'] === 'csrf')) {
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
            if (getenv('EA_GOLDEN_ACTUALS')) {
                $res['actuals'][$sc['name']] = $actual; // migrate.sh show が legacy と並べる
            }
            if ($sc['mode'] === 'strict') {
                $res['strict'][1]++;
                $exp = $golden[$sc['name']];
                if ($status === $exp['status'] && self::same(self::norm($body, $volatile), self::norm($exp['body'], $volatile))) {
                    $res['strict'][0]++;
                } else {
                    $failures[] = "{$sc['name']}: status {$exp['status']}->{$status}";
                    $res['failures'][] = ['scenario' => $sc['name'], 'mode' => 'strict', 'reason' => "status {$exp['status']}->{$status}", 'expected' => $exp, 'actual' => $actual];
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
        $user = $auth === 'session' ? 'administrator' : (is_string($auth) && str_starts_with($auth, 'session:') ? substr($auth, 8) : null);
        if ($auth !== true && $auth !== false && $auth !== 'csrf' && $user === null) {
            throw new \InvalidArgumentException('unknown auth '.json_encode($auth).' (false, true, "session", "session:<ログイン名>", "csrf")');
        }
        if ($loggedIn) {
            $this->app['auth']->forgetGuards();
            $this->flushSession();
            $loggedIn = false;
        }
        if ($user !== null) {
            $this->flushSession();
            $this->actingAs(User::query()->where('username', $user)->firstOrFail());
            $this->withSession(['_token' => self::CSRF_TOKEN]);
            $loggedIn = true;
        } elseif ($auth === 'csrf') {
            // ログインせず CSRF のトークンだけ持つ（legacy では GET /login で cookie を受けただけの状態）
            $this->flushSession();
            $this->withSession(['_token' => self::CSRF_TOKEN]);
        }
    }

    // シナリオの cache（キャッシュの値でしか届かない経路。legacy の採取は同じ値をファイルキャッシュに入れてから送る）。
    // legacy の採取と変異の再生はシナリオごとにキャッシュを全部消すので、target もシナリオの前にキャッシュを空にする
    // （前のシナリオが入れたキーや、回数制限の記録をシナリオをまたいで残さない。S24 の個人情報の削除の回数制限など）。
    private function putCache(array $cache): void
    {
        Cache::flush();
        foreach ($cache as $key => $value) {
            Cache::forever($key, $value);
        }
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
