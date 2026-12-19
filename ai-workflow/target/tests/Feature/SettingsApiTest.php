<?php

namespace Tests\Feature;

use App\Models\Setting;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Hash;
use Tests\TestCase;

class SettingsApiTest extends TestCase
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

    public function test_list_show_update_and_protection_rules(): void
    {
        $headers = $this->adminHeaders();
        Setting::query()->create(['name' => 'company_name', 'value' => 'Company Name']);
        Setting::query()->create(['name' => 'api_token', 'value' => 'secret-tok']);
        Setting::query()->create(['name' => 'ldap_password', 'value' => 'secret-ldap']);

        // Protected settings excluded from collection
        $this->withHeaders($headers)
            ->get('/api/v1/settings?q=company&sort=+name&fields=name,value')
            ->assertOk()
            ->assertExactJson([
                ['name' => 'company_name', 'value' => 'Company Name'],
            ]);

        $this->withHeaders($headers)
            ->get('/api/v1/settings/company_name')
            ->assertOk()
            ->assertExactJson(['name' => 'company_name', 'value' => 'Company Name']);

        $this->withHeaders($headers)
            ->putJson('/api/v1/settings/company_name', ['value' => 'Updated Clinic'])
            ->assertOk()
            ->assertExactJson(['name' => 'company_name', 'value' => 'Updated Clinic']);

        $this->withHeaders($headers)
            ->get('/api/v1/settings/company_name')
            ->assertOk()
            ->assertExactJson(['name' => 'company_name', 'value' => 'Updated Clinic']);

        $this->withHeaders($headers)
            ->putJson('/api/v1/settings/nullable_setting', ['value' => null])
            ->assertOk()
            ->assertExactJson(['name' => 'nullable_setting', 'value' => null]);

        $this->withHeaders($headers)
            ->get('/api/v1/settings/nullable_setting')
            ->assertOk()
            ->assertExactJson(['name' => 'nullable_setting', 'value' => null]);

        // Protected settings blocked with 403 JSON
        $this->withHeaders($headers)->get('/api/v1/settings/api_token')->assertStatus(403)->assertExactJson(['message' => 'This setting cannot be read through the API.']);
        $this->withHeaders($headers)->putJson('/api/v1/settings/ldap_password', ['value' => 'x'])->assertStatus(403)->assertExactJson(['message' => 'This setting cannot be changed through the API.']);

        // Invalid setting names rejected with 400 JSON (catch prefix & suffix regex mutants)
        $this->withHeaders($headers)->get('/api/v1/settings/a_BAD')->assertStatus(400)->assertExactJson(['message' => 'The setting name may only contain lowercase letters, digits and underscores.']);
        $this->withHeaders($headers)->get('/api/v1/settings/BAD_a')->assertStatus(400)->assertExactJson(['message' => 'The setting name may only contain lowercase letters, digits and underscores.']);
        $this->withHeaders($headers)->putJson('/api/v1/settings/a_BAD', ['value' => 'x'])->assertStatus(400)->assertExactJson(['message' => 'The setting name may only contain lowercase letters, digits and underscores.']);
        $this->withHeaders($headers)->putJson('/api/v1/settings/BAD_a', ['value' => 'x'])->assertStatus(400)->assertExactJson(['message' => 'The setting name may only contain lowercase letters, digits and underscores.']);
    }
}
