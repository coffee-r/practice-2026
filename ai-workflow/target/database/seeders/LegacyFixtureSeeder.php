<?php

namespace Database\Seeders;

use Illuminate\Database\Seeder;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Hash;
use Illuminate\Support\Facades\Schema;
use RuntimeException;

/**
 * data/contracts/seeds/<名前>.json の仮想データを target の表に入れる（legacy には scripts/seeds.py が同じものを入れる）。
 * どの仮想データを使うかはスライスの slice.json の seeds。scripts/bootstrap.sh は EA_SEEDS（空白区切り）で、
 * tests/Golden/GoldenScenarioTest は slice.json から名前を渡す。
 *
 * ファイルは legacy の表と列の名前で書いてあるので、ここで target の名前に読み替える:
 * - 表: ea_ を取る（ea_users → users）。
 * - 列: RENAME の表のとおり。ea_users.id_roles は役割の slug（role）に。target の表にない列は捨てる（salt など）。
 * - users: name は first_name と last_name から作る。username と password は同じ id の ea_user_settings から写す
 *   （password がなければ使わない値を入れる。target の users.password は NOT NULL）。
 * target の表や列を変えたら、ここの読み替えも合わせる（仮想データのファイルは legacy の名前のまま変えない）。
 * "_repeat" の展開は scripts/seeds.py の expand と同じ。
 */
class LegacyFixtureSeeder extends Seeder
{
    private const array RENAME = [
        'id_service_categories' => 'service_category_id',
        'id_users' => 'user_id',
        'id_services' => 'service_id',
        'id_users_provider' => 'provider_id',
        'id_users_customer' => 'customer_id',
        'id_users_secretary' => 'secretary_id',
        'create_datetime' => 'created_at',
        'update_datetime' => 'updated_at',
    ];

    // ea_roles の id（legacy の console install が作る順）
    private const array ROLES = [1 => 'admin', 2 => 'provider', 3 => 'customer', 4 => 'secretary'];

    public function run(): void
    {
        $names = preg_split('/[\s,]+/', (string) getenv('EA_SEEDS'), -1, PREG_SPLIT_NO_EMPTY) ?: [];
        $this->load($names);
    }

    /** @param list<string> $names */
    public function load(array $names): void
    {
        $sets = [];
        foreach ($names as $name) {
            $sets[] = self::read($name);
        }
        // users の username と password は ea_user_settings にあるので、先に集めておく
        $settings = [];
        foreach ($sets as $set) {
            foreach (self::expand($set['tables']['ea_user_settings'] ?? []) as $row) {
                $settings[$row['id_users']] = $row;
            }
        }
        $touched = [];
        foreach ($sets as $set) {
            foreach ($set['tables'] ?? [] as $legacyTable => $rows) {
                $table = preg_replace('/^ea_/', '', $legacyTable);
                if (! Schema::hasTable($table)) {
                    throw new RuntimeException("仮想データの表 {$legacyTable} に当たる target の表 {$table} がない（LegacyFixtureSeeder の読み替えを直す）");
                }
                $types = [];
                foreach (Schema::getColumns($table) as $col) {
                    $types[$col['name']] = $col['type_name'];
                }
                foreach (self::expand($rows) as $row) {
                    DB::table($table)->insert(self::mapRow($legacyTable, $row, $types, $settings));
                }
                $touched[$table] = isset($types['id']);
            }
        }
        if (DB::getDriverName() === 'pgsql') {
            foreach ($touched as $table => $hasId) {
                if ($hasId) {
                    DB::statement("SELECT setval(pg_get_serial_sequence('{$table}', 'id'), COALESCE((SELECT MAX(id) FROM {$table}), 1))");
                }
            }
        }
    }

    /**
     * @param  array<string, mixed>  $row
     * @param  array<string, string>  $types
     * @param  array<int, array<string, mixed>>  $settings
     * @return array<string, mixed>
     */
    private static function mapRow(string $legacyTable, array $row, array $types, array $settings): array
    {
        $out = [];
        foreach ($row as $col => $value) {
            if ($legacyTable === 'ea_users' && $col === 'id_roles') {
                $out['role'] = self::ROLES[$value] ?? throw new RuntimeException("不明な id_roles: {$value}");

                continue;
            }
            $out[self::RENAME[$col] ?? $col] = $value;
        }
        if ($legacyTable === 'ea_users') {
            $s = $settings[$row['id']] ?? [];
            $out['name'] = trim(($row['first_name'] ?? '').' '.($row['last_name'] ?? ''));
            $out['username'] = $s['username'] ?? null;
            $out['password'] = $s['password'] ?? Hash::make('seed-unused');
        }
        $out = array_intersect_key($out, $types);
        foreach ($out as $col => $value) {
            if ($value !== null && in_array($types[$col], ['bool', 'boolean'], true)) {
                $out[$col] = (bool) $value;
            } elseif (is_array($value)) {
                $out[$col] = json_encode($value, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
            }
        }

        return $out;
    }

    /** @return array<string, mixed> */
    private static function read(string $name): array
    {
        // GoldenScenarioTest と同じ場所（コンテナでは /var/www/data/contracts に読み取り専用でマウント）
        $dir = getenv('EA_CONTRACTS_DIR') ?: dirname(base_path()).'/data/contracts';
        $file = "{$dir}/seeds/{$name}.json";
        $data = is_file($file) ? json_decode((string) file_get_contents($file), true) : null;
        if (! is_array($data)) {
            throw new RuntimeException("仮想データがない、または読めない: {$file}");
        }

        return $data;
    }

    /**
     * @param  list<array<string, mixed>>  $rows
     * @return list<array<string, mixed>>
     */
    private static function expand(array $rows): array
    {
        $out = [];
        foreach ($rows as $row) {
            if (! isset($row['_repeat'])) {
                $out[] = $row;

                continue;
            }
            $n = (int) $row['_repeat'];
            unset($row['_repeat']);
            for ($i = 1; $i <= $n; $i++) {
                $r = [];
                foreach ($row as $k => $v) {
                    if (is_string($v)) {
                        $v = str_replace('{i}', (string) $i, $v);
                    } elseif ($k === 'id' && is_int($v)) {
                        $v = $v + $i - 1;
                    }
                    $r[$k] = $v;
                }
                $out[] = $r;
            }
        }

        return $out;
    }
}
