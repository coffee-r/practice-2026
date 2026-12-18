<?php

namespace Tests\Feature;

use App\Models\ServiceCategory;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Hash;
use Tests\TestCase;

class ServiceCategoriesApiTest extends TestCase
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

    public function test_requires_valid_admin_basic_auth(): void
    {
        User::query()->create([
            'name' => 'Regular Customer',
            'username' => 'customer1',
            'email' => 'cust@example.org',
            'password' => Hash::make('secret'),
            'role' => 'customer',
        ]);

        $this->get('/api/v1/service_categories')
            ->assertStatus(401)
            ->assertHeader('WWW-Authenticate', 'Basic realm="Easy!Appointments"')
            ->assertHeader('Content-Type', 'application/problem+json')
            ->assertExactJson([
                'type' => 'about:blank',
                'title' => 'Unauthorized',
                'status' => 401,
                'detail' => 'You are not authorized to use the API.',
            ]);

        $this->withHeaders(['Authorization' => 'Basic ' . base64_encode('administrator:')])
            ->get('/api/v1/service_categories')
            ->assertStatus(401);

        $this->withHeaders(['Authorization' => 'Basic ' . base64_encode('customer1:secret')])
            ->get('/api/v1/service_categories')
            ->assertStatus(401);

        $this->withHeaders(['Authorization' => 'Basic ' . base64_encode('unknown:wrong')])
            ->get('/api/v1/service_categories')
            ->assertStatus(401);

        \App\Models\Setting::query()->create(['name' => 'api_token', 'value' => 'secret-bearer-token']);
        $this->withHeaders(['Authorization' => 'Bearer wrong-token'])
            ->get('/api/v1/service_categories')
            ->assertStatus(401);
        $this->withHeaders(['Authorization' => 'Bearer secret-bearer-token'])
            ->get('/api/v1/service_categories')
            ->assertOk();
    }

    public function test_crud_search_sort_pagination_and_fields_projection(): void
    {
        $headers = $this->adminHeaders();

        $this->withHeaders($headers)
            ->get('/api/v1/service_categories')
            ->assertOk()
            ->assertExactJson([]);

        $c1 = $this->withHeaders($headers)
            ->postJson('/api/v1/service_categories', ['name' => 'Haircut', 'description' => 'Styles'])
            ->assertStatus(201)
            ->json();

        $c2 = $this->withHeaders($headers)
            ->postJson('/api/v1/service_categories', ['name' => 'Massage', 'description' => 'Relaxing therapy'])
            ->assertStatus(201)
            ->json();

        $c3 = $this->withHeaders($headers)
            ->postJson('/api/v1/service_categories', ['name' => 'Consultation', 'description' => null])
            ->assertStatus(201)
            ->json();

        $this->withHeaders($headers)
            ->get("/api/v1/service_categories/{$c2['id']}")
            ->assertOk()
            ->assertExactJson([
                'id' => $c2['id'],
                'name' => 'Massage',
                'description' => 'Relaxing therapy',
            ]);

        // Case-insensitive search across name and description (Postgres ILIKE)
        $this->withHeaders($headers)
            ->get('/api/v1/service_categories?q=relax')
            ->assertOk()
            ->assertJsonCount(1)
            ->assertJsonPath('0.id', $c2['id']);

        $this->withHeaders($headers)
            ->get('/api/v1/service_categories?q=Hair')
            ->assertOk()
            ->assertJsonCount(1)
            ->assertJsonPath('0.id', $c1['id']);

        // Sort descending + pagination (page=2, length=1) + empty sort token + invalid sort field ignored
        $this->withHeaders($headers)
            ->get('/api/v1/service_categories?sort=-name,,unknown_field&page=2&length=1')
            ->assertOk()
            ->assertJsonCount(1)
            ->assertJsonPath('0.name', 'Haircut');

        // Explicit + ascending sort and negative page clamping to 1
        $this->withHeaders($headers)
            ->get('/api/v1/service_categories?sort=+id&page=-5&length=-1&fields=id,name')
            ->assertOk()
            ->assertExactJson([
                ['id' => $c1['id'], 'name' => 'Haircut'],
            ]);

        // Update preserving omitted description, and updating description explicitly
        $this->withHeaders($headers)
            ->putJson("/api/v1/service_categories/{$c2['id']}", ['name' => 'Deep Massage'])
            ->assertOk()
            ->assertExactJson([
                'id' => $c2['id'],
                'name' => 'Deep Massage',
                'description' => 'Relaxing therapy',
            ]);

        $this->withHeaders($headers)
            ->putJson("/api/v1/service_categories/{$c2['id']}", ['description' => 'Updated'])
            ->assertOk()
            ->assertExactJson([
                'id' => $c2['id'],
                'name' => 'Deep Massage',
                'description' => 'Updated',
            ]);

        // Delete & 404 checks
        $this->withHeaders($headers)
            ->delete("/api/v1/service_categories/{$c3['id']}")
            ->assertStatus(204)
            ->assertContent('');

        $this->withHeaders($headers)
            ->get("/api/v1/service_categories/{$c3['id']}")
            ->assertStatus(404)
            ->assertHeader('Content-Type', 'application/problem+json')
            ->assertExactJson(['type' => 'about:blank', 'title' => 'Not Found', 'status' => 404]);

        $this->withHeaders($headers)
            ->putJson("/api/v1/service_categories/{$c3['id']}", ['name' => 'Ghost'])
            ->assertStatus(404);

        $this->withHeaders($headers)
            ->delete("/api/v1/service_categories/{$c3['id']}")
            ->assertStatus(404);

        $this->assertNull(ServiceCategory::query()->find($c3['id']));
    }

    public function test_validation_rejects_missing_or_blank_name_on_store_and_update(): void
    {
        $headers = $this->adminHeaders();

        $this->withHeaders($headers)
            ->postJson('/api/v1/service_categories', ['description' => 'missing'])
            ->assertStatus(400)
            ->assertHeader('Content-Type', 'application/problem+json')
            ->assertExactJson([
                'type' => 'about:blank',
                'title' => 'Bad Request',
                'status' => 400,
                'detail' => 'Not all required fields are provided: name is required.',
            ]);

        $this->withHeaders($headers)
            ->postJson('/api/v1/service_categories', ['name' => '   '])
            ->assertStatus(400)
            ->assertJson(['status' => 400, 'title' => 'Bad Request']);

        $this->withHeaders($headers)
            ->postJson('/api/v1/service_categories', ['name' => 123])
            ->assertStatus(400)
            ->assertJson(['status' => 400, 'title' => 'Bad Request']);

        $cat = $this->withHeaders($headers)
            ->postJson('/api/v1/service_categories', ['name' => 'Valid'])
            ->assertStatus(201)
            ->json();

        $this->withHeaders($headers)
            ->putJson("/api/v1/service_categories/{$cat['id']}", ['name' => '   '])
            ->assertStatus(400)
            ->assertJson(['status' => 400, 'title' => 'Bad Request']);

        $this->withHeaders($headers)
            ->putJson("/api/v1/service_categories/{$cat['id']}", ['name' => null])
            ->assertStatus(400)
            ->assertJson(['status' => 400, 'title' => 'Bad Request']);
    }
}
