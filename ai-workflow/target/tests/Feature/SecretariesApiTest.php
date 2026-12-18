<?php

namespace Tests\Feature;

use App\Models\User;
use App\Models\UserSetting;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Hash;
use Tests\TestCase;

class SecretariesApiTest extends TestCase
{
    use RefreshDatabase;

    private function seedUsers(): array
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

        return [
            'headers' => [
                'Authorization' => 'Basic ' . base64_encode('administrator:administrator'),
                'Accept' => 'application/json',
            ],
            'providerId' => $provider->id,
        ];
    }

    public function test_crud_provider_links_and_validation(): void
    {
        ['headers' => $headers, 'providerId' => $pid] = $this->seedUsers();

        $this->withHeaders($headers)->get('/api/v1/secretaries')->assertOk()->assertExactJson([]);

        $sec = $this->withHeaders($headers)
            ->postJson('/api/v1/secretaries', [
                'firstName' => 'Sara',
                'lastName' => 'Desk',
                'email' => 'sara@example.org',
                'providers' => [$pid],
                'settings' => ['username' => 'sara_sec', 'password' => 'secret123'],
            ])
            ->assertStatus(201)
            ->assertJson(['firstName' => 'Sara', 'providers' => [$pid]])
            ->json();

        $this->withHeaders($headers)->get("/api/v1/secretaries/{$sec['id']}?fields=id,providers")->assertOk()->assertExactJson(['id' => $sec['id'], 'providers' => [$pid]]);
        $this->withHeaders($headers)->get('/api/v1/secretaries?q=Sara')->assertOk()->assertJsonCount(1);

        $this->withHeaders($headers)
            ->putJson("/api/v1/secretaries/{$sec['id']}", ['lastName' => 'Front', 'providers' => []])
            ->assertOk()
            ->assertJson(['lastName' => 'Front', 'providers' => []]);

        // Validation
        $this->withHeaders($headers)->postJson('/api/v1/secretaries', ['firstName' => 'Bad', 'lastName' => 'S', 'email' => 'b@e.org', 'providers' => 'not-array', 'settings' => ['username' => 'u1', 'password' => 'secret123']])->assertStatus(400);
        $this->withHeaders($headers)->postJson('/api/v1/secretaries', ['firstName' => 'Bad', 'lastName' => 'S', 'email' => 'b2@e.org', 'providers' => ['abc'], 'settings' => ['username' => 'u2', 'password' => 'secret123']])->assertStatus(400);
        $this->withHeaders($headers)->postJson('/api/v1/secretaries', ['firstName' => 'Bad', 'lastName' => 'S', 'email' => 'b3@e.org', 'providers' => [9999], 'settings' => ['username' => 'u3', 'password' => 'secret123']])->assertStatus(400);
        $this->withHeaders($headers)->postJson('/api/v1/secretaries', ['firstName' => 'Bad', 'email' => 'b4@e.org', 'settings' => ['username' => 'u4', 'password' => 'secret123']])->assertStatus(400);
        $this->withHeaders($headers)->putJson("/api/v1/secretaries/{$sec['id']}", ['providers' => [9999]])->assertStatus(400);
        $this->withHeaders($headers)->putJson("/api/v1/secretaries/{$sec['id']}", ['email' => 'bad'])->assertStatus(400);

        $this->withHeaders($headers)->delete("/api/v1/secretaries/{$sec['id']}")->assertStatus(204);
        $this->withHeaders($headers)->get("/api/v1/secretaries/{$sec['id']}")->assertStatus(404);
        $this->withHeaders($headers)->putJson("/api/v1/secretaries/{$sec['id']}", ['firstName' => 'X'])->assertStatus(404);
        $this->withHeaders($headers)->delete("/api/v1/secretaries/{$sec['id']}")->assertStatus(404);
    }
}
