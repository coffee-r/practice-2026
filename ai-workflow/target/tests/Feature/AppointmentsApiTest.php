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

    private function makeAppointment(array $overrides = []): Appointment
    {
        return Appointment::query()->create(array_merge([
            'book_datetime' => '2026-12-01 00:00:00',
            'start_datetime' => '2026-12-21 09:00:00',
            'end_datetime' => '2026-12-21 09:30:00',
            'hash' => 'abcdefabcdef',
            'color' => '#123456',
            'status' => 'Booked',
            'location' => 'Loc',
            'notes' => 'Note',
            'is_unavailability' => false,
        ], $overrides));
    }

    private function valid(int $pid, int $cid, int $sid, array $overrides = []): array
    {
        return array_merge([
            'start' => '2026-12-21 10:00:00',
            'end' => '2026-12-21 10:30:00',
            'customerId' => $cid,
            'providerId' => $pid,
            'serviceId' => $sid,
        ], $overrides);
    }

    public function test_filters_exclude_non_matching_and_unavailabilities(): void
    {
        ['headers' => $h, 'providerId' => $pid, 'customerId' => $cid, 'serviceId' => $sid] = $this->seedActors();
        $pid2 = User::query()->create(['name' => 'P2', 'email' => 'p2@example.org', 'password' => 'x', 'role' => 'provider'])->id;
        $cid2 = User::query()->create(['name' => 'C2', 'email' => 'c2@example.org', 'password' => 'x', 'role' => 'customer'])->id;
        $sid2 = Service::query()->create(['name' => 'Other', 'duration' => 60])->id;

        $base = ['provider_id' => $pid, 'customer_id' => $cid, 'service_id' => $sid];
        $match = $this->makeAppointment($base);
        $this->makeAppointment(array_merge($base, ['start_datetime' => '2026-12-22 09:00:00', 'end_datetime' => '2026-12-22 09:30:00']));
        $this->makeAppointment(array_merge($base, ['start_datetime' => '2026-12-20 09:00:00', 'end_datetime' => '2026-12-20 09:30:00']));
        $this->makeAppointment(array_merge($base, ['provider_id' => $pid2]));
        $this->makeAppointment(array_merge($base, ['customer_id' => $cid2]));
        $this->makeAppointment(array_merge($base, ['service_id' => $sid2]));
        $unav = $this->makeAppointment(array_merge($base, ['is_unavailability' => true]));

        $this->withHeaders($h)->get('/api/v1/appointments')->assertOk()->assertJsonCount(6);
        $this->withHeaders($h)->get('/api/v1/appointments?date=2026-12-21T15:00:00')->assertOk()->assertJsonCount(4);
        $this->withHeaders($h)->get('/api/v1/appointments?from=2026-12-21T15:00:00')->assertOk()->assertJsonCount(5);
        $this->withHeaders($h)->get('/api/v1/appointments?till=2026-12-21T01:00:00')->assertOk()->assertJsonCount(5);
        $this->withHeaders($h)->get("/api/v1/appointments?providerId={$pid2}")->assertOk()->assertJsonCount(1);
        $this->withHeaders($h)->get("/api/v1/appointments?customerId={$cid2}")->assertOk()->assertJsonCount(1);
        $this->withHeaders($h)->get("/api/v1/appointments?serviceId={$sid2}")->assertOk()->assertJsonCount(1);
        $this->withHeaders($h)
            ->get("/api/v1/appointments?date=2026-12-21&providerId={$pid}&customerId={$cid}&serviceId={$sid}")
            ->assertOk()
            ->assertExactJson([$match->fresh()->toAppointmentApiArray()]);

        $this->withHeaders($h)->get('/api/v1/appointments?fields=id,status&sort=id')->assertOk()->assertJsonPath('0', ['id' => $match->id, 'status' => 'Booked']);
        $this->withHeaders($h)->get('/api/v1/appointments')->assertOk()->assertJsonMissingPath('0.service');

        $this->withHeaders($h)->get("/api/v1/appointments/{$unav->id}")->assertStatus(404);
        $this->withHeaders($h)->putJson("/api/v1/appointments/{$unav->id}", ['status' => 'X'])->assertStatus(404);
        $this->withHeaders($h)->delete("/api/v1/appointments/{$unav->id}")->assertStatus(404);
        $this->assertNotNull(Appointment::query()->find($unav->id));
        $this->assertSame('Booked', $unav->fresh()->status);
    }

    public function test_aggregates_with_missing_relations(): void
    {
        ['headers' => $h] = $this->seedActors();
        $this->makeAppointment();

        $this->withHeaders($h)
            ->get('/api/v1/appointments?aggregates')
            ->assertOk()
            ->assertJsonPath('0.service', null)
            ->assertJsonPath('0.provider', null)
            ->assertJsonPath('0.customer', null);
    }

    public function test_store_defaults_and_auto_end_rules(): void
    {
        ['headers' => $h, 'providerId' => $pid, 'customerId' => $cid, 'serviceId' => $sid] = $this->seedActors();

        $row = $this->withHeaders($h)
            ->postJson('/api/v1/appointments', $this->valid($pid, $cid, $sid, ['end' => '2026-12-21 11:00:00']))
            ->assertStatus(201)
            ->json();
        $this->assertSame('2026-12-21 11:00:00', $row['end']);
        $this->assertSame('#7cbae8', $row['color']);
        $this->assertSame('', $row['status']);
        $this->assertNull($row['location']);
        $this->assertNull($row['notes']);
        $this->assertNull($row['meetingLink']);
        $this->assertNull($row['googleCalendarId']);
        $this->assertNull($row['caldavCalendarId']);
        $this->assertMatchesRegularExpression('/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/', $row['book']);
        $this->assertFalse(Appointment::query()->find($row['id'])->is_unavailability);

        $row = $this->withHeaders($h)
            ->postJson('/api/v1/appointments', $this->valid($pid, $cid, $sid, ['googleCalendarId' => 'g1', 'caldavCalendarId' => 'c1', 'meetingLink' => 'HTTP://x.org', 'color' => '']))
            ->assertStatus(201)
            ->json();
        $this->assertSame('g1', $row['googleCalendarId']);
        $this->assertSame('c1', $row['caldavCalendarId']);
        $this->assertSame('HTTP://x.org', $row['meetingLink']);

        $this->withHeaders($h)->postJson('/api/v1/appointments', $this->valid($pid, $cid, $sid, ['meetingLink' => '']))->assertStatus(201);

        // auto end is not computed when start is unparsable or the service does not exist
        $noEnd = ['start' => '2026-12-21 10:00:00', 'customerId' => $cid, 'providerId' => $pid, 'serviceId' => 9999];
        $this->withHeaders($h)->postJson('/api/v1/appointments', $noEnd)
            ->assertStatus(400)->assertJsonPath('message', 'Not all required fields are provided.');
        $this->withHeaders($h)->postJson('/api/v1/appointments', ['start' => '2026-12-21T10:00', 'customerId' => $cid, 'providerId' => $pid, 'serviceId' => $sid])
            ->assertStatus(400)->assertJsonPath('message', 'Not all required fields are provided.');
        $this->withHeaders($h)->postJson('/api/v1/appointments', ['customerId' => $cid, 'providerId' => $pid, 'serviceId' => $sid])
            ->assertStatus(400)->assertJsonPath('message', 'Not all required fields are provided.');
    }

    public function test_validation_messages_and_boundaries(): void
    {
        ['headers' => $h, 'providerId' => $pid, 'customerId' => $cid, 'serviceId' => $sid] = $this->seedActors();
        $post = fn (array $o) => $this->withHeaders($h)->postJson('/api/v1/appointments', $this->valid($pid, $cid, $sid, $o));
        $required = 'Not all required fields are provided.';

        foreach ([['start' => ''], ['start' => 123], ['end' => 123], ['providerId' => null], ['customerId' => null], ['serviceId' => null]] as $o) {
            $post($o)->assertStatus(400)->assertJsonPath('message', $required);
        }
        $post(['start' => '2026-12-21 10:00'])->assertStatus(400)->assertJsonPath('message', 'The appointment start date time is invalid.');
        $post(['start' => '2026-12-21 10:00:00x'])->assertStatus(400)->assertJsonPath('message', 'The appointment start date time is invalid.');
        $post(['end' => '2026-12-21 10:30'])->assertStatus(400)->assertJsonPath('message', 'The appointment end date time is invalid.');
        $post(['end' => '2026-12-21 10:30:00x'])->assertStatus(400)->assertJsonPath('message', 'The appointment end date time is invalid.');
        $post(['meetingLink' => 'ftp://x.org'])->assertStatus(400)->assertJsonPath('message', 'URL scheme not allowed.');
        $post(['meetingLink' => 'xhttps://x.org'])->assertStatus(400)->assertJsonPath('message', 'URL scheme not allowed.');
        $post(['color' => 'red'])->assertStatus(400)->assertJsonPath('message', 'The provided appointment color is invalid: red');
        $post(['color' => '#1122334'])->assertStatus(400)->assertJsonPath('message', 'The provided appointment color is invalid: #1122334');
        $post(['color' => 'x#112233'])->assertStatus(400)->assertJsonPath('message', 'The provided appointment color is invalid: x#112233');
        $post(['color' => '#AbCdEf'])->assertStatus(201)->assertJsonPath('color', '#AbCdEf');
        $post(['end' => '2026-12-21 10:04:59'])->assertStatus(400)->assertJsonPath('message', 'The appointment duration cannot be less than 5 minutes.');
        $post(['end' => '2026-12-21 09:30:00'])->assertStatus(400)->assertJsonPath('message', 'The appointment duration cannot be less than 5 minutes.');
        $post(['end' => '2026-12-21 10:05:00'])->assertStatus(201);
        $post(['providerId' => $cid])->assertStatus(400)->assertJsonPath('message', 'The appointment provider ID was not found in the database: ' . $cid);
        $post(['customerId' => $pid])->assertStatus(400)->assertJsonPath('message', 'The appointment customer ID was not found in the database: ' . $pid);
        $post(['serviceId' => 9999])->assertStatus(400)->assertJsonPath('message', 'Appointment service id is invalid.');

        Setting::query()->create(['name' => 'require_notes', 'value' => 'true']);
        $post([])->assertStatus(400)->assertJsonPath('message', $required);
        $post(['notes' => 'n'])->assertStatus(201);
        Setting::query()->where('name', 'require_notes')->update(['value' => 'false']);
        $post([])->assertStatus(201);
    }

    public function test_update_keeps_absent_fields_and_applies_present_ones(): void
    {
        ['headers' => $h, 'providerId' => $pid, 'customerId' => $cid, 'serviceId' => $sid] = $this->seedActors();
        $pid2 = User::query()->create(['name' => 'P2', 'email' => 'p2@example.org', 'password' => 'x', 'role' => 'provider'])->id;
        $cid2 = User::query()->create(['name' => 'C2', 'email' => 'c2@example.org', 'password' => 'x', 'role' => 'customer'])->id;
        $sid2 = Service::query()->create(['name' => 'Other', 'duration' => 60])->id;
        $a = $this->makeAppointment([
            'provider_id' => $pid, 'customer_id' => $cid, 'service_id' => $sid,
            'meeting_link' => 'https://m.example.org', 'id_google_calendar' => 'g', 'id_caldav_calendar' => 'c',
        ]);
        $before = $a->fresh()->toAppointmentApiArray();

        $this->withHeaders($h)->putJson("/api/v1/appointments/{$a->id}", [])->assertOk()->assertExactJson($before);

        $changes = [
            'start' => '2026-12-23 08:00:00',
            'end' => '2026-12-23 09:00:00',
            'color' => '#abcdef',
            'status' => 'Done',
            'location' => 'L2',
            'notes' => 'N2',
            'customerId' => $cid2,
            'providerId' => $pid2,
            'serviceId' => $sid2,
            'meetingLink' => 'https://n.example.org',
            'googleCalendarId' => 'g2',
            'caldavCalendarId' => 'c2',
        ];
        $this->withHeaders($h)->putJson("/api/v1/appointments/{$a->id}", $changes)
            ->assertOk()
            ->assertExactJson(array_merge($before, $changes));

        $this->withHeaders($h)->putJson("/api/v1/appointments/{$a->id}", ['end' => '2026-12-23 08:01:00'])
            ->assertStatus(400)->assertJsonPath('message', 'The appointment duration cannot be less than 5 minutes.');
        $this->assertSame('2026-12-23 09:00:00', $a->fresh()->end_datetime);
    }
}
