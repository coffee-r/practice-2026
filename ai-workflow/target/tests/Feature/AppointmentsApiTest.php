<?php

namespace Tests\Feature;

use App\Models\Appointment;
use App\Models\Service;
use App\Models\Setting;
use App\Models\User;
use App\Models\UserSetting;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Hash;
use Tests\TestCase;

class AppointmentsApiTest extends TestCase
{
    use RefreshDatabase;

    private function seedActors(): array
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
            'password' => Hash::make('secret123'),
            'role' => 'provider',
        ]);
        UserSetting::query()->create(['user_id' => $provider->id, 'username' => 'janedoe']);
        $customer = User::query()->create([
            'name' => 'James Doe',
            'first_name' => 'James',
            'last_name' => 'Doe',
            'email' => 'james@example.org',
            'password' => Hash::make('secret123'),
            'role' => 'customer',
        ]);
        $service = Service::query()->create(['name' => 'Consultation', 'duration' => 30]);

        return [
            'headers' => [
                'Authorization' => 'Basic ' . base64_encode('administrator:administrator'),
                'Accept' => 'application/json',
            ],
            'providerId' => $provider->id,
            'customerId' => $customer->id,
            'serviceId' => $service->id,
        ];
    }

    public function test_crud_auto_end_filters_aggregates_and_validation(): void
    {
        ['headers' => $headers, 'providerId' => $pid, 'customerId' => $cid, 'serviceId' => $sid] = $this->seedActors();

        $appt = $this->withHeaders($headers)
            ->postJson('/api/v1/appointments', [
                'start' => '2026-12-21 09:00:00',
                'location' => 'Room 1',
                'notes' => 'Initial',
                'status' => 'Booked',
                'color' => '#112233',
                'meetingLink' => 'https://meet.example.org/abc',
                'customerId' => $cid,
                'providerId' => $pid,
                'serviceId' => $sid,
            ])
            ->assertStatus(201)
            ->assertJson([
                'start' => '2026-12-21 09:00:00',
                'end' => '2026-12-21 09:30:00',
                'color' => '#112233',
                'status' => 'Booked',
                'customerId' => $cid,
                'providerId' => $pid,
                'serviceId' => $sid,
                'location' => 'Room 1',
                'notes' => 'Initial',
                'meetingLink' => 'https://meet.example.org/abc',
                'googleCalendarId' => null,
                'caldavCalendarId' => null,
            ])
            ->assertJsonStructure(['id', 'book', 'hash'])
            ->json();
        $this->assertCount(15, $appt);
        $this->assertNotEmpty($appt['book']);
        $this->assertSame(12, strlen($appt['hash']));

        $this->withHeaders($headers)->get("/api/v1/appointments/{$appt['id']}?fields=id,status")->assertOk()->assertExactJson(['id' => $appt['id'], 'status' => 'Booked']);
        $this->withHeaders($headers)->get("/api/v1/appointments?date=2026-12-21&from=2026-12-21&till=2026-12-21&serviceId={$sid}&providerId={$pid}&customerId={$cid}&sort=-start")->assertOk()->assertJsonCount(1);
        $this->withHeaders($headers)->get('/api/v1/appointments?q=Initial')->assertOk()->assertJsonCount(1);

        $this->withHeaders($headers)
            ->get('/api/v1/appointments?aggregates')
            ->assertOk()
            ->assertJsonPath('0.service.id', $sid)
            ->assertJsonPath('0.provider.id', $pid)
            ->assertJsonPath('0.customer.id', $cid);

        $this->withHeaders($headers)
            ->putJson("/api/v1/appointments/{$appt['id']}", ['status' => 'Confirmed', 'notes' => 'Updated'])
            ->assertOk()
            ->assertJson(['status' => 'Confirmed', 'notes' => 'Updated']);

        // require_notes enforcement
        Setting::query()->create(['name' => 'require_notes', 'value' => '1']);
        $this->withHeaders($headers)
            ->postJson('/api/v1/appointments', [
                'start' => '2026-12-21 10:00:00',
                'end' => '2026-12-21 10:30:00',
                'customerId' => $cid,
                'providerId' => $pid,
                'serviceId' => $sid,
            ])
            ->assertStatus(400);
        Setting::query()->where('name', 'require_notes')->update(['value' => '0']);

        $invalid = [
            ['start' => '2026-12-21 10:00:00', 'end' => '2026-12-21 10:30:00', 'providerId' => $pid, 'serviceId' => $sid],
            ['start' => 'bad', 'end' => '2026-12-21 10:30:00', 'customerId' => $cid, 'providerId' => $pid, 'serviceId' => $sid],
            ['start' => '2026-12-21 10:00:00', 'end' => 'bad', 'customerId' => $cid, 'providerId' => $pid, 'serviceId' => $sid],
            ['start' => '2026-12-21 10:00:00', 'end' => '2026-12-21 10:30:00', 'meetingLink' => 'javascript:alert(1)', 'customerId' => $cid, 'providerId' => $pid, 'serviceId' => $sid],
            ['start' => '2026-12-21 10:00:00', 'end' => '2026-12-21 10:30:00', 'color' => 'red', 'customerId' => $cid, 'providerId' => $pid, 'serviceId' => $sid],
            ['start' => '2026-12-21 10:00:00', 'end' => '2026-12-21 10:04:00', 'customerId' => $cid, 'providerId' => $pid, 'serviceId' => $sid],
            ['start' => '2026-12-21 10:00:00', 'end' => '2026-12-21 10:30:00', 'customerId' => 9999, 'providerId' => $pid, 'serviceId' => $sid],
            ['start' => '2026-12-21 10:00:00', 'end' => '2026-12-21 10:30:00', 'customerId' => $cid, 'providerId' => 9999, 'serviceId' => $sid],
            ['start' => '2026-12-21 10:00:00', 'end' => '2026-12-21 10:30:00', 'customerId' => $cid, 'providerId' => $pid, 'serviceId' => 9999],
        ];
        foreach ($invalid as $p) {
            $this->withHeaders($headers)->postJson('/api/v1/appointments', $p)->assertStatus(400);
        }

        $this->withHeaders($headers)->putJson("/api/v1/appointments/{$appt['id']}", ['customerId' => 9999])->assertStatus(400);

        $this->withHeaders($headers)->delete("/api/v1/appointments/{$appt['id']}")->assertStatus(204);
        $this->withHeaders($headers)->get("/api/v1/appointments/{$appt['id']}")->assertStatus(404);
        $this->withHeaders($headers)->putJson("/api/v1/appointments/{$appt['id']}", ['status' => 'X'])->assertStatus(404);
        $this->withHeaders($headers)->delete("/api/v1/appointments/{$appt['id']}")->assertStatus(404);
        $this->assertNull(Appointment::query()->find($appt['id']));
    }
}
