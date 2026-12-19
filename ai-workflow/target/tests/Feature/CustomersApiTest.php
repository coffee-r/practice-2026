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

    public function test_store_defaults_role_scope_sorting_and_own_email_on_update(): void
    {
        $headers = $this->adminHeaders();
        $admin = User::query()->where('role', 'admin')->firstOrFail();

        $a = $this->withHeaders($headers)
            ->postJson('/api/v1/customers', ['firstName' => 'Ann', 'lastName' => 'Able', 'email' => 'ann@example.org', 'phone' => '1', 'role' => 'admin'])
            ->assertStatus(201)
            ->assertJson(['timezone' => 'UTC', 'language' => 'english'])
            ->json();
        $b = $this->withHeaders($headers)
            ->postJson('/api/v1/customers', ['firstName' => 'Bob', 'lastName' => 'Zed', 'email' => 'bob@example.org', 'phone' => '2', 'timezone' => 'Asia/Tokyo'])
            ->assertStatus(201)
            ->assertJson(['timezone' => 'Asia/Tokyo', 'language' => 'english'])
            ->json();

        $created = User::query()->find($a['id']);
        $this->assertSame('customer', $created->role);
        $this->assertSame('Ann Able', $created->name);
        $this->assertNotEmpty($created->password);

        // Only customers are listed; admin is excluded.
        $this->withHeaders($headers)->get('/api/v1/customers?sort=-lastName&fields=id')
            ->assertOk()
            ->assertExactJson([['id' => $b['id']], ['id' => $a['id']]]);
        $this->withHeaders($headers)->get('/api/v1/customers?sort=lastName&fields=id')
            ->assertOk()
            ->assertExactJson([['id' => $a['id']], ['id' => $b['id']]]);
        $this->withHeaders($headers)->get('/api/v1/customers?q=Zed&fields=id')
            ->assertOk()
            ->assertExactJson([['id' => $b['id']]]);

        // Non-customer ids are not reachable through this endpoint.
        $this->withHeaders($headers)->get("/api/v1/customers/{$admin->id}")->assertStatus(404);
        $this->withHeaders($headers)->putJson("/api/v1/customers/{$admin->id}", ['city' => 'X'])->assertStatus(404);
        $this->withHeaders($headers)->delete("/api/v1/customers/{$admin->id}")->assertStatus(404);
        $this->assertNotNull(User::query()->find($admin->id));

        // Updating with the customer's own email is allowed; another customer's email is not.
        $this->withHeaders($headers)
            ->putJson("/api/v1/customers/{$a['id']}", ['email' => 'ann@example.org', 'notes' => 'kept'])
            ->assertOk()
            ->assertExactJson([
                'id' => $a['id'], 'firstName' => 'Ann', 'lastName' => 'Able', 'email' => 'ann@example.org',
                'phone' => '1', 'address' => null, 'city' => null, 'zip' => null, 'notes' => 'kept',
                'timezone' => 'UTC', 'language' => 'english',
                'customField1' => null, 'customField2' => null, 'customField3' => null,
                'customField4' => null, 'customField5' => null, 'ldapDn' => null,
            ]);
        $this->withHeaders($headers)
            ->putJson("/api/v1/customers/{$a['id']}", ['email' => 'bob@example.org'])
            ->assertStatus(400)
            ->assertJson(['message' => 'The provided email address is already in use, please use a different one.']);
        $this->withHeaders($headers)
            ->putJson("/api/v1/customers/{$a['id']}", ['lastName' => ''])
            ->assertStatus(400)
            ->assertJson(['message' => 'Not all required fields are provided.']);
        $this->assertSame('Able', User::query()->find($a['id'])->last_name);

        $this->withHeaders($headers)->get("/api/v1/customers/{$b['id']}")
            ->assertOk()
            ->assertJson(['id' => $b['id'], 'firstName' => 'Bob', 'timezone' => 'Asia/Tokyo']);
    }
}
