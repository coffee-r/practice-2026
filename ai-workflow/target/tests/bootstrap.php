<?php

// テスト DB の切り替え。scripts/prepare-test-db.sh と対になる。
// - TEST_TOKEN（Infection や ParaTest がスレッドごとに渡す番号）があれば、スレッド専用の DB を使う。
//   スレッドが同じ DB を取り合うと、MSI が実行ごとにぶれる。
// - EA_TEST_DB_PREPARED=1 なら、DB はマイグレーション済みとみなし、RefreshDatabase の migrate:fresh を飛ばす。
//   各テストはトランザクションで包まれてロールバックされる。Infection は変異体ごとにプロセスを起こすので、
//   これがないと変異体の数だけ migrate:fresh が走る（Oracle では DDL が重く、致命的に遅くなる）。
// どちらの環境変数もなければ、Laravel の標準どおりに動く。

require __DIR__.'/../vendor/autoload.php';

$token = getenv('TEST_TOKEN');
if ($token !== false && $token !== '') {
    $database = (getenv('DB_DATABASE') ?: 'ea_target_test').'_'.$token;
    putenv("DB_DATABASE={$database}");
    $_ENV['DB_DATABASE'] = $database;
    $_SERVER['DB_DATABASE'] = $database;
}

if (getenv('EA_TEST_DB_PREPARED') === '1') {
    Illuminate\Foundation\Testing\RefreshDatabaseState::$migrated = true;
}
