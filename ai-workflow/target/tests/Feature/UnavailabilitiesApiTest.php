<?php

namespace Tests\Feature;

use App\Models\Appointment;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Hash;
use Tests\TestCase;

class UnavailabilitiesApiTest extends TestCase
{
    use RefreshDatabase;

    private function seedAdminAndProvider(): array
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

        return [
            'headers' => [
                'Authorization' => 'Basic ' . base64_encode('administrator:administrator'),
                'Accept' => 'application/json',
            ],
            'providerId' => $provider->id,
        ];
    }

    public function test_crud_and_validation(): void
    {
        ['headers' => $headers, 'providerId' => $pid] = $this->seedAdminAndProvider();

        $this->withHeaders($headers)->get('/api/v1/unavailabilities')->assertOk()->assertExactJson([]);

        $u = $this->withHeaders($headers)
            ->postJson('/api/v1/unavailabilities', [
                'start' => '2026-12-21 10:00:00',
                'end' => '2026-12-21 11:00:00',
                'location' => 'Room 2',
                'notes' => 'Lunch',
                'providerId' => $pid,
            ])
            ->assertStatus(201)
            ->assertJson([
                'start' => '2026-12-21 10:00:00',
                'end' => '2026-12-21 11:00:00',
                'location' => 'Room 2',
                'notes' => 'Lunch',
                'providerId' => $pid,
                'googleCalendarId' => null,
                'caldavCalendarId' => null,
            ])
            ->assertJsonStructure(['id', 'book', 'hash'])
            ->json();
        $this->assertCount(10, $u);
        $this->assertNotEmpty($u['book']);
        $this->assertSame(12, strlen($u['hash']));

        $this->withHeaders($headers)->get("/api/v1/unavailabilities/{$u['id']}?fields=id,providerId")->assertOk()->assertExactJson(['id' => $u['id'], 'providerId' => $pid]);
        $this->withHeaders($headers)->get('/api/v1/unavailabilities?q=Room 2&sort=-start')->assertOk()->assertJsonCount(1);

        $this->withHeaders($headers)
            ->putJson("/api/v1/unavailabilities/{$u['id']}", ['end' => '2026-12-21 12:00:00', 'notes' => 'Extended'])
            ->assertOk()
            ->assertJson(['end' => '2026-12-21 12:00:00', 'notes' => 'Extended']);

        // Validation
        $invalid = [
            [['end' => '2026-12-21 11:00:00', 'providerId' => $pid], 'Not all required fields are provided.'],
            [['start' => 123, 'end' => '2026-12-21 11:00:00', 'providerId' => $pid], 'Not all required fields are provided.'],
            [['start' => '2026-12-21 10:00:00', 'providerId' => $pid], 'Not all required fields are provided.'],
            [['start' => '2026-12-21 10:00:00', 'end' => 123, 'providerId' => $pid], 'Not all required fields are provided.'],
            [['start' => '2026-12-21 10:00:00', 'end' => '2026-12-21 11:00:00'], 'Not all required fields are provided.'],
            [['start' => 'bad', 'end' => '2026-12-21 11:00:00', 'providerId' => $pid], 'The unavailability start date time is invalid.'],
            [['start' => '2026-12-21 10:00:00', 'end' => 'bad', 'providerId' => $pid], 'The unavailability end date time is invalid.'],
            [['start' => '2026-12-21 10:00:00', 'end' => '2026-12-21 10:04:00', 'providerId' => $pid], 'The unavailability duration cannot be less than 5 minutes.'],
            [['start' => '2026-12-21 10:00:00', 'end' => '2026-12-21 11:00:00', 'providerId' => 9999], 'The unavailability provider ID was not found in the database: 9999'],
        ];
        foreach ($invalid as [$p, $msg]) {
            $this->withHeaders($headers)
                ->postJson('/api/v1/unavailabilities', $p)
                ->assertStatus(400)
                ->assertJson(['status' => 400, 'detail' => $msg]);
        }

        // Exact 5-minute boundary succeeds
        $fiveMin = $this->withHeaders($headers)
            ->postJson('/api/v1/unavailabilities', [
                'start' => '2026-12-21 13:00:00',
                'end' => '2026-12-21 13:05:00',
                'providerId' => $pid,
            ])
            ->assertStatus(201)
            ->json();

        $this->withHeaders($headers)->putJson("/api/v1/unavailabilities/{$u['id']}", ['providerId' => 9999])->assertStatus(400);

        $this->withHeaders($headers)->delete("/api/v1/unavailabilities/{$fiveMin['id']}")->assertStatus(204);
        $this->withHeaders($headers)->get("/api/v1/unavailabilities/{$fiveMin['id']}")->assertStatus(404);
        $this->withHeaders($headers)->putJson("/api/v1/unavailabilities/{$fiveMin['id']}", ['notes' => 'x'])->assertStatus(404);
        $this->withHeaders($headers)->delete("/api/v1/unavailabilities/{$fiveMin['id']}")->assertStatus(404);
        $this->assertNull(Appointment::query()->find($fiveMin['id']));
    }
}
