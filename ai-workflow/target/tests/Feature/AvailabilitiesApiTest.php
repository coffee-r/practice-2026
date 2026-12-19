<?php

namespace Tests\Feature;

use App\Models\Appointment;
use App\Models\BlockedPeriod;
use App\Models\Service;
use App\Models\Setting;
use App\Models\User;
use App\Models\UserSetting;
use App\Models\WorkingPlanException;
use App\Services\AvailabilityService;
use DateTime;
use DateTimeZone;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Hash;
use Tests\TestCase;

class AvailabilitiesApiTest extends TestCase
{
    use RefreshDatabase;

    protected function setUp(): void
    {
        parent::setUp();
        // HTTP のテストは 2026-12-21 からの日付を使う。今を固定しないと、その日を過ぎると空き時間が空になる
        $this->freezeClock();
    }

    private function seedScheduleActors(int $attendants = 1): array
    {
        User::query()->create([
            'name' => 'Admin',
            'username' => 'administrator',
            'email' => 'admin@example.org',
            'password' => Hash::make('administrator'),
            'role' => 'admin',
        ]);
        $provider = User::query()->create([
            'name' => 'Jane Doe',
            'first_name' => 'Jane',
            'last_name' => 'Doe',
            'email' => 'jane@example.org',
            'timezone' => 'UTC',
            'password' => Hash::make('secret123'),
            'role' => 'provider',
        ]);
        $plan = [
            'monday' => ['start' => '09:00', 'end' => '13:00', 'breaks' => [['start' => '11:00', 'end' => '11:30']]],
            'tuesday' => ['start' => '09:00', 'end' => '12:00', 'breaks' => []],
        ];
        UserSetting::query()->create([
            'user_id' => $provider->id,
            'username' => 'janedoe',
            'working_plan' => json_encode($plan),
        ]);
        $customer = User::query()->create([
            'name' => 'James Doe',
            'first_name' => 'James',
            'last_name' => 'Doe',
            'email' => 'james@example.org',
            'password' => Hash::make('secret123'),
            'role' => 'customer',
        ]);
        $service = Service::query()->create([
            'name' => 'Session',
            'duration' => 30,
            'slot_interval' => 30,
            'attendants_number' => $attendants,
        ]);

        Setting::query()->insert([
            ['name' => 'book_advance_timeout', 'value' => '30'],
            ['name' => 'future_booking_limit', 'value' => '90'],
        ]);

        return [
            'headers' => [
                'Authorization' => 'Basic ' . base64_encode('administrator:administrator'),
                'Accept' => 'application/json',
            ],
            'provider' => $provider,
            'customer' => $customer,
            'service' => $service,
        ];
    }

    public function test_endpoint_single_attendant_exceptions_and_blocked_periods(): void
    {
        ['headers' => $headers, 'provider' => $provider, 'customer' => $customer, 'service' => $service] = $this->seedScheduleActors(1);

        // Monday baseline with break 11:00-11:30
        $this->withHeaders($headers)
            ->get("/api/v1/availabilities?providerId={$provider->id}&serviceId={$service->id}&date=2026-12-21")
            ->assertOk()
            ->assertExactJson(['09:00', '09:30', '10:00', '10:30', '11:30', '12:00', '12:30']);

        // Appointment 09:30-10:00 & Unavailability 12:00-13:00
        Appointment::query()->create([
            'start_datetime' => '2026-12-21 09:30:00',
            'end_datetime' => '2026-12-21 10:00:00',
            'provider_id' => $provider->id,
            'customer_id' => $customer->id,
            'service_id' => $service->id,
            'is_unavailability' => false,
        ]);
        Appointment::query()->create([
            'start_datetime' => '2026-12-21 12:00:00',
            'end_datetime' => '2026-12-21 13:00:00',
            'provider_id' => $provider->id,
            'is_unavailability' => true,
        ]);

        $this->withHeaders($headers)
            ->get("/api/v1/availabilities?providerId={$provider->id}&serviceId={$service->id}&date=2026-12-21")
            ->assertOk()
            ->assertExactJson(['09:00', '10:00', '10:30', '11:30']);

        // Partial blocked period 10:00-10:30 on Monday
        BlockedPeriod::query()->create([
            'name' => 'Brief',
            'start_datetime' => '2026-12-21 10:00:00',
            'end_datetime' => '2026-12-21 10:30:00',
        ]);
        $this->withHeaders($headers)
            ->get("/api/v1/availabilities?providerId={$provider->id}&serviceId={$service->id}&date=2026-12-21")
            ->assertOk()
            ->assertExactJson(['09:00', '10:30', '11:30']);

        // Working plan exception on Tuesday + Day off on Wednesday + Full day blocked on Thursday
        WorkingPlanException::query()->create([
            'start_date' => '2026-12-22',
            'end_date' => '2026-12-22',
            'start_time' => '10:00:00',
            'end_time' => '11:30:00',
            'breaks' => json_encode([['start' => '10:30', 'end' => '11:00']]),
            'provider_id' => $provider->id,
        ]);
        WorkingPlanException::query()->create([
            'start_date' => '2026-12-23',
            'end_date' => '2026-12-23',
            'start_time' => null,
            'end_time' => null,
            'provider_id' => $provider->id,
        ]);
        BlockedPeriod::query()->create([
            'name' => 'Closed',
            'start_datetime' => '2026-12-24 00:00:00',
            'end_datetime' => '2026-12-24 23:59:59',
        ]);

        $this->withHeaders($headers)->get("/api/v1/availabilities?providerId={$provider->id}&serviceId={$service->id}&date=2026-12-22")->assertOk()->assertExactJson(['10:00', '11:00']);
        $this->withHeaders($headers)->get("/api/v1/availabilities?providerId={$provider->id}&serviceId={$service->id}&date=2026-12-23")->assertOk()->assertExactJson([]);
        $this->withHeaders($headers)->get("/api/v1/availabilities?providerId={$provider->id}&serviceId={$service->id}&date=2026-12-24")->assertOk()->assertExactJson([]);
        // Unconfigured working day (Sunday 2026-12-27)
        $this->withHeaders($headers)->get("/api/v1/availabilities?providerId={$provider->id}&serviceId={$service->id}&date=2026-12-27")->assertOk()->assertExactJson([]);

        // Validation errors
        $this->withHeaders($headers)->get("/api/v1/availabilities?providerId=9999&serviceId={$service->id}&date=2026-12-21")->assertStatus(400);
        $this->withHeaders($headers)->get("/api/v1/availabilities?providerId={$provider->id}&serviceId=9999&date=2026-12-21")->assertStatus(400);
    }

    public function test_multi_attendant_and_time_boundaries(): void
    {
        ['provider' => $provider, 'customer' => $customer, 'service' => $service] = $this->seedScheduleActors(2);
        $otherService = Service::query()->create(['name' => 'Other', 'duration' => 30, 'attendants_number' => 1]);

        // 1 booking at 09:00 leaves 1 slot remaining for 09:00; other service at 10:00 blocks 10:00 completely
        Appointment::query()->create([
            'start_datetime' => '2026-12-21 09:00:00',
            'end_datetime' => '2026-12-21 09:30:00',
            'provider_id' => $provider->id,
            'customer_id' => $customer->id,
            'service_id' => $service->id,
            'is_unavailability' => false,
        ]);
        Appointment::query()->create([
            'start_datetime' => '2026-12-21 10:00:00',
            'end_datetime' => '2026-12-21 10:30:00',
            'provider_id' => $provider->id,
            'customer_id' => $customer->id,
            'service_id' => $otherService->id,
            'is_unavailability' => false,
        ]);

        $svc = app(AvailabilityService::class);
        $now = new DateTime('2026-12-21 08:40:00', new DateTimeZone('UTC')); // +30m timeout => > 09:10
        $hours = $svc->getAvailableHours('2026-12-21', $service, $provider, $now);

        $this->assertNotContains('09:00', $hours);
        $this->assertContains('09:30', $hours);
        $this->assertNotContains('10:00', $hours);
        $this->assertContains('10:30', $hours);

        // Future limit beyond 90 days returns empty
        $tooFar = $svc->getAvailableHours('2027-06-01', $service, $provider, $now);
        $this->assertSame([], $tooFar);
    }

    // ---- helpers for direct service tests ----

    private int $seq = 0;

    /**
     * @param  array<int, array{start: string, end: string}>  $breaks
     */
    private function makeProvider(string $start = '09:00', string $end = '12:00', array $breaks = [], string $tz = 'UTC', bool $withSettings = true): User
    {
        $this->seq++;
        $provider = User::query()->create([
            'name' => 'Provider ' . $this->seq,
            'first_name' => 'P',
            'last_name' => 'N' . $this->seq,
            'email' => "provider{$this->seq}@example.org",
            'timezone' => $tz,
            'password' => 'x',
            'role' => 'provider',
        ]);
        if ($withSettings) {
            $day = ['start' => $start, 'end' => $end, 'breaks' => $breaks];
            $plan = [];
            foreach (['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'] as $d) {
                $plan[$d] = $day;
            }
            UserSetting::query()->create([
                'user_id' => $provider->id,
                'username' => 'provider' . $this->seq,
                'working_plan' => json_encode($plan),
            ]);
        }

        return $provider->fresh();
    }

    private function makeService(int $duration = 30, int $interval = 30, int $attendants = 1): Service
    {
        return Service::query()->create([
            'name' => 'Svc ' . (++$this->seq),
            'duration' => $duration,
            'slot_interval' => $interval,
            'attendants_number' => $attendants,
        ])->fresh();
    }

    private function setSetting(string $name, ?string $value): void
    {
        Setting::query()->where('name', $name)->delete();
        if ($value !== null) {
            Setting::query()->insert(['name' => $name, 'value' => $value]);
        }
    }

    private function hours(string $date, Service $service, User $provider, string $now, string $tz = 'UTC'): array
    {
        return app(AvailabilityService::class)->getAvailableHours($date, $service, $provider, new DateTime($now, new DateTimeZone($tz)));
    }

    private function book(User $provider, ?Service $service, string $start, string $end, bool $unavailability = false): void
    {
        Appointment::query()->create([
            'start_datetime' => $start,
            'end_datetime' => $end,
            'provider_id' => $provider->id,
            'service_id' => $service?->id,
            'is_unavailability' => $unavailability,
        ]);
    }

    private function defaultSettings(): void
    {
        $this->setSetting('book_advance_timeout', '0');
        $this->setSetting('future_booking_limit', '90');
    }

    // ---- tests ----

    public function test_error_details_include_requested_ids(): void
    {
        ['headers' => $headers, 'provider' => $provider, 'service' => $service] = $this->seedScheduleActors(1);

        $this->withHeaders($headers)->get("/api/v1/availabilities?providerId=9999&serviceId={$service->id}&date=2026-12-21")
            ->assertStatus(400)
            ->assertJsonPath('message', 'The provided provider ID was not found in the database: 9999');
        $this->withHeaders($headers)->get("/api/v1/availabilities?providerId={$provider->id}&serviceId=8888&date=2026-12-21")
            ->assertStatus(400)
            ->assertJsonPath('message', 'The provided service ID was not found in the database: 8888');
    }

    public function test_overlapping_and_touching_breaks(): void
    {
        $this->defaultSettings();
        $provider = $this->makeProvider('09:00', '13:00', [
            ['start' => '10:00', 'end' => '10:30'],
            ['start' => '11:30', 'end' => '12:00'],
            ['start' => '09:30', 'end' => '09:45'],
            ['start' => '10:15', 'end' => '10:30'],
            ['start' => '09:30', 'end' => '09:40'],
            ['start' => '11:10', 'end' => '11:10'],
            ['start' => '14:00', 'end' => '15:00'],
        ]);
        $service = $this->makeService();

        $this->assertSame(['09:00', '10:30', '11:00', '12:00', '12:30'], $this->hours('2026-12-22', $service, $provider, '2026-12-22 00:00:00'));
    }

    public function test_zero_duration_service_keeps_period_edges(): void
    {
        $this->defaultSettings();
        $provider = $this->makeProvider('09:00', '11:00', [
            ['start' => '09:00', 'end' => '09:15'],
            ['start' => '10:00', 'end' => '11:00'],
        ]);
        $service = $this->makeService(0, 30);
        $this->assertSame(['09:15', '09:45'], $this->hours('2026-12-22', $service, $provider, '2026-12-22 00:00:00'));

        $this->book($provider, $service, '2026-12-22 09:15:00', '2026-12-22 09:30:00');
        $this->book($provider, $service, '2026-12-22 09:50:00', '2026-12-22 10:00:00');
        $this->assertSame(['09:30'], $this->hours('2026-12-22', $service, $provider, '2026-12-22 00:00:00'));
    }

    public function test_single_attendant_restarts_grid_after_appointment_and_ignores_empty_events(): void
    {
        $this->defaultSettings();
        $provider = $this->makeProvider('09:00', '12:00');
        $service = $this->makeService();
        $this->book($provider, $service, '2026-12-22 09:15:00', '2026-12-22 09:45:00');
        $this->book($provider, $service, '2026-12-22 10:10:00', '2026-12-22 10:10:00');

        $this->assertSame(['09:45', '10:15', '10:45', '11:15'], $this->hours('2026-12-22', $service, $provider, '2026-12-22 00:00:00'));
    }

    public function test_partial_day_blocked_period_from_midnight(): void
    {
        $this->defaultSettings();
        $provider = $this->makeProvider('09:00', '12:00');
        $service = $this->makeService();
        BlockedPeriod::query()->create(['name' => 'Morning', 'start_datetime' => '2026-12-22 00:00:00', 'end_datetime' => '2026-12-22 10:00:00']);

        $this->assertSame(['10:00', '10:30', '11:00', '11:30'], $this->hours('2026-12-22', $service, $provider, '2026-12-22 00:00:00'));
    }

    public function test_provider_without_settings_and_exception_with_half_hour_start(): void
    {
        $this->defaultSettings();
        $service = $this->makeService();
        $noSettings = $this->makeProvider(withSettings: false);
        $this->assertSame([], $this->hours('2026-12-22', $service, $noSettings, '2026-12-22 00:00:00'));

        $provider = $this->makeProvider('09:00', '12:00');
        WorkingPlanException::query()->create([
            'start_date' => '2026-12-23',
            'end_date' => '2026-12-23',
            'start_time' => '10:30:00',
            'end_time' => '11:45:00',
            'provider_id' => $provider->id,
        ]);
        $this->assertSame(['10:30', '11:00'], $this->hours('2026-12-23', $service, $provider, '2026-12-22 00:00:00'));
    }

    public function test_slot_interval_fallback_and_minimum(): void
    {
        $this->defaultSettings();
        $provider = $this->makeProvider('09:00', '10:00');

        $fallback = $this->makeService(30, 0);
        $this->assertSame(['09:00', '09:15', '09:30'], $this->hours('2026-12-22', $fallback, $provider, '2026-12-22 00:00:00'));

        $short = $this->makeProvider('09:00', '09:32');
        $everyMinute = $this->makeService(30, 1);
        $this->assertSame(['09:00', '09:01', '09:02'], $this->hours('2026-12-22', $everyMinute, $short, '2026-12-22 00:00:00'));

        $multi = $this->makeService(30, 0, 2);
        $this->assertSame(['09:00', '09:15', '09:30'], $this->hours('2026-12-22', $multi, $provider, '2026-12-22 00:00:00'));
        $multiEveryMinute = $this->makeService(30, 1, 2);
        $this->assertSame(['09:00', '09:01', '09:02'], $this->hours('2026-12-22', $multiEveryMinute, $short, '2026-12-22 00:00:00'));
    }

    public function test_advance_timeout_uses_provider_timezone(): void
    {
        $this->defaultSettings();
        $this->setSetting('book_advance_timeout', '30');
        $provider = $this->makeProvider('09:00', '12:00', [], 'Asia/Tokyo');
        $service = $this->makeService();

        $this->assertSame(['10:00', '10:30', '11:00', '11:30'], $this->hours('2026-12-22', $service, $provider, '2026-12-22 00:10:00'));
    }

    public function test_advance_timeout_boundaries(): void
    {
        $this->defaultSettings();
        $provider = $this->makeProvider('09:00', '10:00');
        $service = $this->makeService();
        $all = ['09:00', '09:30'];
        $late = ['09:30'];

        $this->setSetting('book_advance_timeout', '30');
        $this->assertSame($late, $this->hours('2026-12-22', $service, $provider, '2026-12-22 08:30:00'));

        $this->setSetting('book_advance_timeout', '-30');
        $this->assertSame($late, $this->hours('2026-12-22', $service, $provider, '2026-12-22 09:00:30'));

        $this->setSetting('book_advance_timeout', '0');
        $this->assertSame($all, $this->hours('2026-12-22', $service, $provider, '2026-12-22 08:59:30'));

        $this->setSetting('book_advance_timeout', null);
        $this->assertSame($late, $this->hours('2026-12-22', $service, $provider, '2026-12-22 09:00:30'));
        $this->assertSame($all, $this->hours('2026-12-22', $service, $provider, '2026-12-22 08:59:30'));
    }

    public function test_future_booking_limit_boundaries(): void
    {
        $this->defaultSettings();
        $provider = $this->makeProvider('09:00', '10:00');
        $service = $this->makeService();
        $all = ['09:00', '09:30'];

        $this->setSetting('future_booking_limit', '-5');
        $this->assertSame($all, $this->hours('2026-12-21', $service, $provider, '2026-12-21 08:00:00'));

        $this->setSetting('future_booking_limit', '0');
        $this->assertSame([], $this->hours('2026-12-22', $service, $provider, '2026-12-21 08:00:00'));
        $this->assertSame([], $this->hours('2026-12-21', $service, $provider, '2026-12-21 00:00:00'));

        $this->setSetting('future_booking_limit', null);
        $this->assertSame($all, $this->hours('2027-03-21', $service, $provider, '2026-12-21 08:00:00'));
        $this->assertSame([], $this->hours('2027-03-22', $service, $provider, '2026-12-21 08:00:00'));
    }

    public function test_reference_time_is_not_modified(): void
    {
        $this->defaultSettings();
        $this->setSetting('book_advance_timeout', '30');
        $provider = $this->makeProvider('09:00', '10:00');
        $service = $this->makeService();
        $now = new DateTime('2026-12-22 08:00:00', new DateTimeZone('UTC'));

        app(AvailabilityService::class)->getAvailableHours('2026-12-22', $service, $provider, $now);
        $this->assertSame('2026-12-22 08:00:00', $now->format('Y-m-d H:i:s'));
    }

    public function test_multi_attendant_full_day(): void
    {
        $this->defaultSettings();
        $provider = $this->makeProvider('09:00', '13:00', [['start' => '11:00', 'end' => '11:30']]);
        $service = $this->makeService(30, 30, 2);
        $other = $this->makeService(30, 30, 1);

        $this->book($provider, $service, '2026-12-22 09:00:00', '2026-12-22 09:30:00');
        $this->book($provider, $other, '2026-12-22 10:00:00', '2026-12-22 10:30:00');
        $this->book($provider, $service, '2026-12-22 11:30:00', '2026-12-22 12:00:00');
        $this->book($provider, $service, '2026-12-22 11:30:00', '2026-12-22 12:00:00');
        $this->book($provider, null, '2026-12-22 12:00:00', '2026-12-22 12:30:00', true);
        BlockedPeriod::query()->create(['name' => 'Late', 'start_datetime' => '2026-12-22 12:30:00', 'end_datetime' => '2026-12-22 13:00:00']);

        $this->assertSame(['09:00', '09:30', '10:30'], $this->hours('2026-12-22', $service, $provider, '2026-12-22 00:00:00'));
    }
}
