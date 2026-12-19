<?php

namespace Tests;

use Carbon\CarbonImmutable;
use Illuminate\Foundation\Testing\TestCase as BaseTestCase;
use Illuminate\Support\Carbon;
use RuntimeException;

abstract class TestCase extends BaseTestCase
{
    /**
     * 「今」を固定する（UTC）。$at がなければ data/contracts/clock.env の FAKETIME（legacy の採取と同じ日時）。
     * legacy の時刻は採取で1つにしか固定できないので、時間帯や期間で変わる処理の境界（11:00 の前後など）は、
     * $at を渡した手書きのテストで確かめる（期待値は legacy のコードを読んで決める。ゴールデンでは確かめられない）。
     * 効くのは Carbon（now()、today() を含む）だけ。今を読むコードは Carbon で読む（new DateTime('now') や date() は固定されない）。
     * 固定は Laravel がテストの終わりに外す。
     */
    protected function freezeClock(?string $at = null): CarbonImmutable
    {
        if ($at === null) {
            $file = (getenv('EA_CONTRACTS_DIR') ?: dirname(__DIR__, 2).'/data/contracts').'/clock.env';
            $env = @file_get_contents($file);
            if ($env === false || ! preg_match('/^FAKETIME=(.+)$/m', $env, $m)) {
                throw new RuntimeException("FAKETIME が読めない: {$file}");
            }
            $at = trim($m[1]);
        }
        $now = CarbonImmutable::parse($at, 'UTC');
        Carbon::setTestNow($now);
        CarbonImmutable::setTestNow($now);

        return $now;
    }
}
