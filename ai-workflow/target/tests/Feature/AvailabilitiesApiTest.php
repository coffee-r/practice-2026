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
}
