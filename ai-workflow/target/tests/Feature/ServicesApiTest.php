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
        $this->withHeaders($headers)->get("/api/v1/services/{$second['id']}")->assertStatus(404)->assertExactJson(['message' => 'Not Found']);
        $this->withHeaders($headers)->putJson("/api/v1/services/{$second['id']}", ['name' => 'X'])->assertStatus(404);
        $this->withHeaders($headers)->delete("/api/v1/services/{$second['id']}")->assertStatus(404);
    }

    public function test_validation_boundaries_on_store_and_update(): void
    {
        $headers = $this->adminHeaders();

        $cases = [
            [['duration' => 30, 'attendantsNumber' => 1], 'missing name'],
            [['name' => '   ', 'duration' => 30, 'attendantsNumber' => 1], 'blank name'],
            [['name' => 'S', 'duration' => 0, 'attendantsNumber' => 1], 'duration is 0'],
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
                ->assertJsonStructure(['message']);
        }

        $svc = $this->withHeaders($headers)
            ->postJson('/api/v1/services', ['name' => 'Valid', 'duration' => 30, 'attendantsNumber' => 1])
            ->assertStatus(201)
            ->json();

        $this->withHeaders($headers)
            ->putJson("/api/v1/services/{$svc['id']}", ['duration' => 0])
            ->assertStatus(400)
            ->assertJsonStructure(['message']);

        $this->withHeaders($headers)
            ->putJson("/api/v1/services/{$svc['id']}", ['duration' => 4])
            ->assertStatus(400)
            ->assertJsonStructure(['message']);
    }

    public function test_store_applies_defaults_when_optional_fields_are_omitted(): void
    {
        $headers = $this->adminHeaders();

        $created = $this->withHeaders($headers)
            ->postJson('/api/v1/services', ['name' => 'Defaults', 'attendantsNumber' => 1, 'isPrivate' => null])
            ->assertStatus(201)
            ->json();

        $this->assertSame([
            'id' => $created['id'],
            'name' => 'Defaults',
            'duration' => 30,
            'price' => 0,
            'currency' => null,
            'description' => null,
            'location' => null,
            'slotInterval' => 15,
            'attendantsNumber' => 1,
            'isPrivate' => false,
            'serviceCategoryId' => null,
        ], $created);
        $this->assertSame('#7cbae8', Service::query()->find($created['id'])->color);
    }

    public function test_store_casts_numeric_strings_in_the_response(): void
    {
        $headers = $this->adminHeaders();
        $cat = ServiceCategory::query()->create(['name' => 'Wellness']);

        $created = $this->withHeaders($headers)
            ->postJson('/api/v1/services', [
                'name' => 'Strings',
                'duration' => '60',
                'price' => '85.5',
                'slotInterval' => '30',
                'attendantsNumber' => '2',
                'isPrivate' => 1,
                'serviceCategoryId' => (string) $cat->id,
            ])
            ->assertStatus(201)
            ->json();

        $this->assertSame(60, $created['duration']);
        $this->assertSame(85.5, $created['price']);
        $this->assertSame(30, $created['slotInterval']);
        $this->assertSame(2, $created['attendantsNumber']);
        $this->assertTrue($created['isPrivate']);
        $this->assertSame($cat->id, $created['serviceCategoryId']);

        $this->assertSame('Wellness', Service::query()->find($created['id'])->category()->first()->name);
    }

    public function test_update_keeps_fields_that_are_not_sent(): void
    {
        $headers = $this->adminHeaders();
        $cat = ServiceCategory::query()->create(['name' => 'Wellness']);

        $before = $this->withHeaders($headers)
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
            ->json();

        $after = $this->withHeaders($headers)
            ->putJson("/api/v1/services/{$before['id']}", ['attendantsNumber' => 3])
            ->assertOk()
            ->json();

        $this->assertSame(array_merge($before, ['attendantsNumber' => 3]), $after);
        $this->assertSame('#112233', Service::query()->find($before['id'])->color);
    }

    public function test_search_matches_name(): void
    {
        $headers = $this->adminHeaders();

        $match = $this->withHeaders($headers)
            ->postJson('/api/v1/services', ['name' => 'Aroma Therapy', 'attendantsNumber' => 1, 'description' => 'Relax'])
            ->json();
        $this->withHeaders($headers)
            ->postJson('/api/v1/services', ['name' => 'Express Trim', 'attendantsNumber' => 1, 'description' => 'Quick'])
            ->assertStatus(201);

        $this->withHeaders($headers)
            ->get('/api/v1/services?q=aroma&fields=id')
            ->assertOk()
            ->assertExactJson([['id' => $match['id']]]);
    }

    public function test_validation_error_details(): void
    {
        $headers = $this->adminHeaders();

        $cases = [
            [['name' => 123, 'attendantsNumber' => 1], 'Not all required fields are provided: name is required.'],
            [['name' => 'S', 'attendantsNumber' => 1, 'serviceCategoryId' => 9999], 'The provided category ID was not found in the database: 9999'],
            [['name' => 'S', 'attendantsNumber' => 1, 'color' => 'red'], 'The provided service color is invalid: red'],
            [['name' => 'S', 'attendantsNumber' => 1, 'color' => 'x#112233'], 'The provided service color is invalid: x#112233'],
            [['name' => 'S', 'attendantsNumber' => 1, 'color' => '#1122334'], 'The provided service color is invalid: #1122334'],
            [['name' => 'S', 'attendantsNumber' => 1, 'duration' => 0], 'The service duration cannot be less than 5 minutes long.'],
            [['name' => 'S', 'attendantsNumber' => 1, 'duration' => 4], 'The service duration cannot be less than 5 minutes long.'],
            [['name' => 'S', 'attendantsNumber' => 1, 'duration' => 'abc'], 'The service duration cannot be less than 5 minutes long.'],
            [['name' => 'S', 'attendantsNumber' => 1, 'price' => -5], 'The service price cannot be negative: -5'],
            [['name' => 'S', 'attendantsNumber' => 1, 'slotInterval' => 'abc'], 'The service slot interval must be at least 1 minute.'],
            [['name' => 'S', 'attendantsNumber' => 0], 'The provided attendants number is invalid: 0'],
            [['name' => 'S', 'attendantsNumber' => 'abc'], 'The provided attendants number is invalid: abc'],
            [['name' => 'S'], 'The provided attendants number is invalid: '],
        ];

        foreach ($cases as [$payload, $message]) {
            $this->withHeaders($headers)
                ->postJson('/api/v1/services', $payload)
                ->assertStatus(400)
                ->assertExactJson(['message' => $message]);
        }
    }
}
