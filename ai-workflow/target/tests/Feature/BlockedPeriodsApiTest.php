<?php

namespace Tests\Feature;

use App\Models\BlockedPeriod;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Hash;
use Tests\TestCase;

class BlockedPeriodsApiTest extends TestCase
{
    use RefreshDatabase;

    private function adminHeaders(): array
    {
        User::query()->create([
            'name' => 'Admin',
            'username' => 'administrator',
            'email' => 'admin@example.org',
            'password' => Hash::make('administrator'),
            'role' => 'admin',
        ]);

        return [
            'Authorization' => 'Basic ' . base64_encode('administrator:administrator'),
            'Accept' => 'application/json',
        ];
    }

    public function test_crud_search_sort_and_validation(): void
    {
        $headers = $this->adminHeaders();

        $this->withHeaders($headers)->get('/api/v1/blocked_periods')->assertOk()->assertExactJson([]);

        $bp = $this->withHeaders($headers)
            ->postJson('/api/v1/blocked_periods', [
                'name' => 'Holiday',
                'start' => '2026-12-25 00:00:00',
                'end' => '2026-12-25 23:59:59',
                'notes' => 'Closed',
            ])
            ->assertStatus(201)
            ->assertJson([
                'name' => 'Holiday',
                'start' => '2026-12-25 00:00:00',
                'end' => '2026-12-25 23:59:59',
                'notes' => 'Closed',
            ])
            ->json();

        $this->withHeaders($headers)
            ->get("/api/v1/blocked_periods/{$bp['id']}?fields=id,name")
            ->assertOk()
            ->assertExactJson(['id' => $bp['id'], 'name' => 'Holiday']);

        $this->withHeaders($headers)
            ->get('/api/v1/blocked_periods?q=Closed&sort=-start')
            ->assertOk()
            ->assertJsonCount(1);

        $this->withHeaders($headers)
            ->putJson("/api/v1/blocked_periods/{$bp['id']}", ['name' => 'Updated Holiday'])
            ->assertOk()
            ->assertJson(['name' => 'Updated Holiday', 'notes' => 'Closed']);

        // Validation errors
        $invalidPayloads = [
            ['start' => '2026-12-25 00:00:00', 'end' => '2026-12-25 01:00:00'],
            ['name' => '  ', 'start' => '2026-12-25 00:00:00', 'end' => '2026-12-25 01:00:00'],
            ['name' => 'X', 'end' => '2026-12-25 01:00:00'],
            ['name' => 'X', 'start' => '2026-12-25 00:00:00'],
            ['name' => 'X', 'start' => 'invalid', 'end' => '2026-12-25 01:00:00'],
            ['name' => 'X', 'start' => '2026-12-25 00:00:00', 'end' => 'invalid'],
            ['name' => 'X', 'start' => '2026-12-25 01:00:00', 'end' => '2026-12-25 01:00:00'],
            ['name' => 'X', 'start' => '2026-12-25 02:00:00', 'end' => '2026-12-25 01:00:00'],
        ];
        foreach ($invalidPayloads as $payload) {
            $this->withHeaders($headers)->postJson('/api/v1/blocked_periods', $payload)->assertStatus(400);
        }

        $this->withHeaders($headers)
            ->putJson("/api/v1/blocked_periods/{$bp['id']}", ['start' => '2026-12-26 00:00:00'])
            ->assertStatus(400);

        $this->withHeaders($headers)->delete("/api/v1/blocked_periods/{$bp['id']}")->assertStatus(204)->assertContent('');
        $this->withHeaders($headers)->get("/api/v1/blocked_periods/{$bp['id']}")->assertStatus(404);
        $this->withHeaders($headers)->putJson("/api/v1/blocked_periods/{$bp['id']}", ['name' => 'X'])->assertStatus(404);
        $this->withHeaders($headers)->delete("/api/v1/blocked_periods/{$bp['id']}")->assertStatus(404);
        $this->assertNull(BlockedPeriod::query()->find($bp['id']));
    }
}
