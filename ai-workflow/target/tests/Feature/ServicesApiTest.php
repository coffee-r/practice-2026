<?php

namespace Tests\Feature;

use App\Models\Service;
use App\Models\ServiceCategory;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Hash;
use Tests\TestCase;

class ServicesApiTest extends TestCase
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

    public function test_crud_search_sort_fields_and_null_category(): void
    {
        $headers = $this->adminHeaders();
        $cat = ServiceCategory::query()->create(['name' => 'Wellness']);

        $created = $this->withHeaders($headers)
            ->postJson('/api/v1/services', [
                'name' => 'Aroma Therapy',
                'duration' => 60,
                'price' => 85.5,
                'currency' => 'USD',
                'description' => 'Relax session',
                'location' => 'Room A',
                'color' => '#112233',
                'slotInterval' => 30,
                'attendantsNumber' => 2,
                'isPrivate' => true,
                'serviceCategoryId' => $cat->id,
            ])
            ->assertStatus(201)
            ->assertJson([
                'name' => 'Aroma Therapy',
                'duration' => 60,
                'price' => 85.5,
                'currency' => 'USD',
                'description' => 'Relax session',
                'location' => 'Room A',
                'slotInterval' => 30,
                'attendantsNumber' => 2,
                'isPrivate' => true,
                'serviceCategoryId' => $cat->id,
            ])
            ->json();
        $this->assertIsInt($created['id']);
        $this->assertArrayNotHasKey('color', $created);

        // Defaults check + null serviceCategoryId
        $second = $this->withHeaders($headers)
            ->postJson('/api/v1/services', [
                'name' => 'Minimum Service',
                'duration' => 5,
                'price' => 0,
                'slotInterval' => 1,
                'attendantsNumber' => 1,
            ])
            ->assertStatus(201)
            ->assertJson([
                'duration' => 5,
                'price' => 0,
                'slotInterval' => 1,
                'attendantsNumber' => 1,
                'isPrivate' => false,
                'serviceCategoryId' => null,
            ])
            ->json();

        $this->withHeaders($headers)
            ->get("/api/v1/services/{$created['id']}?fields=id,name")
            ->assertOk()
            ->assertExactJson(['id' => $created['id'], 'name' => 'Aroma Therapy']);

        $this->withHeaders($headers)
            ->get('/api/v1/services?q=relax&sort=-duration&fields=id,name,duration')
            ->assertOk()
            ->assertExactJson([
                ['id' => $created['id'], 'name' => 'Aroma Therapy', 'duration' => 60],
            ]);

        $this->withHeaders($headers)
            ->putJson("/api/v1/services/{$created['id']}", ['name' => 'Updated Aroma', 'duration' => 90, 'price' => 120])
            ->assertOk()
            ->assertJson([
                'id' => $created['id'],
                'name' => 'Updated Aroma',
                'duration' => 90,
                'price' => 120,
                'currency' => 'USD',
            ]);

        // Deleting category sets service_category_id to null via FK constraint
        $this->assertSame('Wellness', Service::query()->find($created['id'])->category->name);
        $cat->delete();
        $this->assertNull(Service::query()->find($created['id'])->service_category_id);

        // Delete + 404 paths
        $this->withHeaders($headers)->delete("/api/v1/services/{$second['id']}")->assertStatus(204)->assertContent('');
        $this->withHeaders($headers)->get("/api/v1/services/{$second['id']}")->assertStatus(404)->assertExactJson(['type' => 'about:blank', 'title' => 'Not Found', 'status' => 404]);
        $this->withHeaders($headers)->putJson("/api/v1/services/{$second['id']}", ['name' => 'X'])->assertStatus(404);
        $this->withHeaders($headers)->delete("/api/v1/services/{$second['id']}")->assertStatus(404);
    }

    public function test_validation_boundaries_on_store_and_update(): void
    {
        $headers = $this->adminHeaders();

        $cases = [
            [['duration' => 30, 'attendantsNumber' => 1], 'missing name'],
            [['name' => '   ', 'duration' => 30, 'attendantsNumber' => 1], 'blank name'],
            [['name' => 'S', 'duration' => 0, 'attendantsNumber' => 1], 'zero duration'],
            [['name' => 'S', 'duration' => 4, 'attendantsNumber' => 1], 'duration below 5'],
            [['name' => 'S', 'duration' => 30, 'price' => -0.01, 'attendantsNumber' => 1], 'negative price'],
            [['name' => 'S', 'duration' => 30, 'slotInterval' => 0, 'attendantsNumber' => 1], 'slotInterval < 1'],
            [['name' => 'S', 'duration' => 30], 'missing attendantsNumber'],
            [['name' => 'S', 'duration' => 30, 'attendantsNumber' => 0], 'attendantsNumber < 1'],
            [['name' => 'S', 'duration' => 30, 'attendantsNumber' => 1, 'serviceCategoryId' => 9999], 'unknown category'],
            [['name' => 'S', 'duration' => 30, 'attendantsNumber' => 1, 'color' => 'red'], 'invalid hex color'],
            [['name' => 'S', 'duration' => 30, 'attendantsNumber' => 1, 'color' => '#12345'], 'short hex color'],
        ];

        foreach ($cases as [$payload, $label]) {
            $this->withHeaders($headers)
                ->postJson('/api/v1/services', $payload)
                ->assertStatus(400)
                ->assertJson(['status' => 400, 'title' => 'Bad Request']);
        }

        $svc = $this->withHeaders($headers)
            ->postJson('/api/v1/services', ['name' => 'Valid', 'duration' => 30, 'attendantsNumber' => 1])
            ->assertStatus(201)
            ->json();

        $this->withHeaders($headers)
            ->putJson("/api/v1/services/{$svc['id']}", ['duration' => 4])
            ->assertStatus(400)
            ->assertJson(['status' => 400, 'title' => 'Bad Request']);
    }
}
