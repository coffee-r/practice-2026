<?php

namespace Tests\Feature;

use App\Models\User;
use App\Models\UserSetting;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Hash;
use Tests\TestCase;

class AdminsApiTest extends TestCase
{
    use RefreshDatabase;

    private function adminHeaders(): array
    {
        $admin = User::query()->create([
            'name' => 'John Doe',
            'first_name' => 'John',
            'last_name' => 'Doe',
            'username' => 'administrator',
            'email' => 'john@example.org',
            'password' => Hash::make('administrator'),
            'role' => 'admin',
        ]);
        UserSetting::query()->create([
            'user_id' => $admin->id,
            'username' => 'administrator',
            'password' => $admin->password,
            'notifications' => true,
            'calendar_view' => 'default',
        ]);

        return [
            'Authorization' => 'Basic ' . base64_encode('administrator:administrator'),
            'Accept' => 'application/json',
        ];
    }

    public function test_crud_validation_and_last_admin_guard(): void
    {
        $headers = $this->adminHeaders();

        $this->withHeaders($headers)->get('/api/v1/admins')->assertOk()->assertJsonCount(1);

        $created = $this->withHeaders($headers)
            ->postJson('/api/v1/admins', [
                'firstName' => 'Clara',
                'lastName' => 'Admin',
                'email' => 'clara@example.org',
                'mobile' => '+1999',
                'state' => 'CA',
                'settings' => [
                    'username' => 'clara_admin',
                    'password' => 'secret123',
                    'notifications' => false,
                    'calendarView' => 'table',
                ],
            ])
            ->assertStatus(201)
            ->assertJson([
                'firstName' => 'Clara',
                'mobile' => '+1999',
                'state' => 'CA',
                'settings' => [
                    'username' => 'clara_admin',
                    'notifications' => false,
                    'calendarView' => 'table',
                ],
            ])
            ->json();

        $this->withHeaders($headers)
            ->get("/api/v1/admins/{$created['id']}?fields=id,firstName")
            ->assertOk()
            ->assertExactJson(['id' => $created['id'], 'firstName' => 'Clara']);

        $this->withHeaders($headers)
            ->putJson("/api/v1/admins/{$created['id']}", [
                'lastName' => 'Updated',
                'settings' => ['password' => 'newpass123', 'notifications' => true],
            ])
            ->assertOk()
            ->assertJson([
                'lastName' => 'Updated',
                'settings' => ['username' => 'clara_admin', 'notifications' => true, 'calendarView' => 'table'],
            ]);

        // Default notifications=true & calendarView=default when omitted
        $defaultAdmin = $this->withHeaders($headers)
            ->postJson('/api/v1/admins', [
                'firstName' => 'Def',
                'lastName' => 'Admin',
                'email' => 'def@example.org',
                'settings' => ['username' => 'def_admin', 'password' => 'secret123'],
            ])
            ->assertStatus(201)
            ->assertJson([
                'settings' => ['username' => 'def_admin', 'notifications' => true, 'calendarView' => 'default'],
            ])
            ->json();
        $this->withHeaders($headers)->delete("/api/v1/admins/{$defaultAdmin['id']}")->assertStatus(204);

        // Validation failures
        $invalid = [
            ['firstName' => 'X', 'lastName' => 'Y'],
            ['firstName' => 'X', 'lastName' => 'Y', 'email' => 'bad', 'settings' => ['username' => 'u1', 'password' => 'secret123']],
            ['firstName' => 'X', 'lastName' => 'Y', 'email' => 'x@y.com', 'settings' => ['username' => 'administrator', 'password' => 'secret123']],
            ['firstName' => 'X', 'lastName' => 'Y', 'email' => 'x@y.com', 'settings' => ['username' => 'u2', 'password' => '123']],
            ['firstName' => 'X', 'lastName' => 'Y', 'email' => 'x@y.com', 'settings' => ['username' => 'u3']],
            ['firstName' => 'X', 'lastName' => 'Y', 'email' => 'x@y.com', 'settings' => ['username' => 'u4', 'password' => 'secret123', 'calendarView' => 'bad']],
            ['firstName' => 'X', 'lastName' => 'Y', 'email' => 'clara@example.org', 'settings' => ['username' => 'u5', 'password' => 'secret123']],
        ];
        foreach ($invalid as $p) {
            $this->withHeaders($headers)->postJson('/api/v1/admins', $p)->assertStatus(400);
        }

        $this->withHeaders($headers)->putJson("/api/v1/admins/{$created['id']}", ['email' => 'bad'])->assertStatus(400);

        // Delete created admin succeeds, deleting last remaining admin fails with 500
        $this->withHeaders($headers)->delete("/api/v1/admins/{$created['id']}")->assertStatus(204);
        $this->withHeaders($headers)->get("/api/v1/admins/{$created['id']}")->assertStatus(404);
        $this->withHeaders($headers)->putJson("/api/v1/admins/{$created['id']}", ['firstName' => 'X'])->assertStatus(404);
        $this->withHeaders($headers)->delete("/api/v1/admins/{$created['id']}")->assertStatus(404);

        $remainingId = User::query()->where('role', 'admin')->value('id');
        $this->withHeaders($headers)->delete("/api/v1/admins/{$remainingId}")->assertStatus(500);
    }
}
