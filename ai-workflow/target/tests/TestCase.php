<?php

namespace Tests;

use Carbon\CarbonImmutable;
use Illuminate\Foundation\Testing\TestCase as BaseTestCase;
use Illuminate\Support\Carbon;
use RuntimeException;

abstract class TestCase extends BaseTestCase
{
    /**
     * 「今」を legacy の採取と同じ日時に固定する（contracts/clock.env の FAKETIME、UTC）。
     * 効くのは Carbon（now()、today() を含む）だけ。今を読むコードは Carbon で読む（new DateTime('now') や date() は固定されない）。
     * 固定は Laravel がテストの終わりに外す。
     */
    protected function freezeClock(): CarbonImmutable
    {
        $file = (getenv('EA_CONTRACTS_DIR') ?: dirname(__DIR__, 2).'/contracts').'/clock.env';
        $env = @file_get_contents($file);
        if ($env === false || ! preg_match('/^FAKETIME=(.+)$/m', $env, $m)) {
            throw new RuntimeException("FAKETIME が読めない: {$file}");
        }
        $now = CarbonImmutable::parse(trim($m[1]), 'UTC');
        Carbon::setTestNow($now);
        CarbonImmutable::setTestNow($now);

        return $now;
    }
}
