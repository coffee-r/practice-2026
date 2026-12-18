<?php

namespace Tests\Feature;

use App\Models\Setting;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Hash;
use Tests\TestCase;

class CustomersApiTest extends TestCase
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
        Setting::query()->insert([
            ['name' => 'require_first_name', 'value' => '1'],
            ['name' => 'require_last_name', 'value' => '1'],
            ['name' => 'require_email', 'value' => '1'],
            ['name' => 'require_phone_number', 'value' => '1'],
        ]);

        return [
            'Authorization' => 'Basic ' . base64_encode('administrator:administrator'),
            'Accept' => 'application/json',
        ];
    }

    public function test_crud_full_name_search_and_validation(): void
    {
        $headers = $this->adminHeaders();

        $c = $this->withHeaders($headers)
            ->postJson('/api/v1/customers', [
                'firstName' => 'Alice',
                'lastName' => 'Smith',
                'email' => 'alice@example.org',
                'phone' => '+15550101',
                'address' => '1 Main St',
                'city' => 'Tokyo',
                'zip' => '100-0001',
                'notes' => 'VIP',
                'customField1' => 'cf1',
                'customField2' => 'cf2',
                'customField3' => 'cf3',
                'customField4' => 'cf4',
                'customField5' => 'cf5',
                'ldapDn' => 'cn=alice',
            ])
            ->assertStatus(201)
            ->assertJson([
                'firstName' => 'Alice',
                'lastName' => 'Smith',
                'email' => 'alice@example.org',
                'customField1' => 'cf1',
                'ldapDn' => 'cn=alice',
            ])
            ->json();

        $this->withHeaders($headers)
            ->get("/api/v1/customers/{$c['id']}?fields=id,firstName")
            ->assertOk()
            ->assertExactJson(['id' => $c['id'], 'firstName' => 'Alice']);

        $this->withHeaders($headers)
            ->get('/api/v1/customers?q=Alice Smith&sort=-lastName')
            ->assertOk()
            ->assertJsonCount(1);

        // Customer search ignores staff-only columns (state/mobile) & uses 'User' fallback if names optional
        User::query()->where('id', $c['id'])->update(['state' => 'SecretState']);
        $this->withHeaders($headers)->get('/api/v1/customers?q=SecretState')->assertOk()->assertJsonCount(0);
        Setting::query()->whereIn('name', ['require_first_name', 'require_last_name'])->update(['value' => '0']);
        $anon = $this->withHeaders($headers)
            ->postJson('/api/v1/customers', ['email' => 'anon@example.org', 'phone' => '1'])
            ->assertStatus(201)
            ->json();
        $this->assertSame('User', User::query()->find($anon['id'])->name);
        $this->withHeaders($headers)->delete("/api/v1/customers/{$anon['id']}")->assertStatus(204);
        Setting::query()->whereIn('name', ['require_first_name', 'require_last_name'])->update(['value' => '1']);

        $this->withHeaders($headers)
            ->putJson("/api/v1/customers/{$c['id']}", ['city' => 'Osaka'])
            ->assertOk()
            ->assertJson(['city' => 'Osaka', 'firstName' => 'Alice']);
        $this->assertSame('Alice Smith', User::query()->find($c['id'])->name);

        // Validation: missing required, bad email, duplicate email
        $this->withHeaders($headers)->postJson('/api/v1/customers', ['firstName' => 'NoLast', 'email' => 'a@b.com', 'phone' => '1'])->assertStatus(400)->assertJson(['message' => 'Not all required fields are provided.']);
        $this->withHeaders($headers)->postJson('/api/v1/customers', ['firstName' => 'B', 'lastName' => 'C', 'email' => 'bad', 'phone' => '1'])->assertStatus(400)->assertJson(['message' => 'Invalid email address provided: bad']);
        $this->withHeaders($headers)->postJson('/api/v1/customers', ['firstName' => 'B', 'lastName' => 'C', 'email' => 'alice@example.org', 'phone' => '1'])->assertStatus(400)->assertJson(['message' => 'The provided email address is already in use, please use a different one.']);
        $this->withHeaders($headers)->putJson("/api/v1/customers/{$c['id']}", ['email' => 'bad-email'])->assertStatus(400)->assertJson(['message' => 'Invalid email address provided: bad-email']);

        $this->withHeaders($headers)->delete("/api/v1/customers/{$c['id']}")->assertStatus(204);
        $this->withHeaders($headers)->get("/api/v1/customers/{$c['id']}")->assertStatus(404);
        $this->withHeaders($headers)->putJson("/api/v1/customers/{$c['id']}", ['city' => 'X'])->assertStatus(404);
        $this->withHeaders($headers)->delete("/api/v1/customers/{$c['id']}")->assertStatus(404);
    }
}
