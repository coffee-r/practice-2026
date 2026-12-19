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
            ->assertHeader('Content-Type', 'application/json')
            ->assertExactJson([
                'message' => 'You are not authorized to use the API.',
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
            ->assertHeader('Content-Type', 'application/json')
            ->assertExactJson(['message' => 'Not Found']);

        $this->withHeaders($headers)
            ->putJson("/api/v1/service_categories/{$c3['id']}", ['name' => 'Ghost'])
            ->assertStatus(404);

        $this->withHeaders($headers)
            ->delete("/api/v1/service_categories/{$c3['id']}")
            ->assertStatus(404);

        $this->assertNull(ServiceCategory::query()->find($c3['id']));
    }

    public function test_bearer_token_without_configured_api_token_falls_back_to_basic_auth(): void
    {
        $this->withHeaders(['Authorization' => 'Bearer any-token'])
            ->get('/api/v1/service_categories')
            ->assertStatus(401)
            ->assertHeader('WWW-Authenticate', 'Basic realm="Easy!Appointments"');
    }

    public function test_blank_basic_credentials_are_rejected_even_if_a_matching_user_exists(): void
    {
        // 空の資格情報は DB を見る前に弾く。空の username / password を持つ admin がいても通さない。
        User::query()->create([
            'name' => 'Blank Password Admin',
            'username' => 'blankpass',
            'email' => 'blankpass@example.org',
            'password' => Hash::make(''),
            'role' => 'admin',
        ]);
        User::query()->create([
            'name' => 'Blank Username Admin',
            'username' => '',
            'email' => 'blankuser@example.org',
            'password' => Hash::make('secret'),
            'role' => 'admin',
        ]);

        $this->withHeaders(['Authorization' => 'Basic ' . base64_encode('blankpass:')])
            ->get('/api/v1/service_categories')
            ->assertStatus(401);

        $this->withHeaders(['Authorization' => 'Basic ' . base64_encode(':secret')])
            ->get('/api/v1/service_categories')
            ->assertStatus(401);
    }

    /**
     * @param  array<int, array{0: string, 1: string|null}>  $rows
     * @return array<int, int>
     */
    private function seedCategories(array $headers, array $rows): array
    {
        $ids = [];
        foreach ($rows as [$name, $description]) {
            $ids[] = $this->withHeaders($headers)
                ->postJson('/api/v1/service_categories', ['name' => $name, 'description' => $description])
                ->assertStatus(201)
                ->json('id');
        }

        return $ids;
    }

    public function test_search_matches_substrings_anywhere_in_name_or_description(): void
    {
        $headers = $this->adminHeaders();
        [$haircut, $massage] = $this->seedCategories($headers, [
            ['Haircut', 'All styles'],
            ['Massage', 'Relaxing therapy'],
        ]);

        $this->withHeaders($headers)
            ->get('/api/v1/service_categories?q=ssag')
            ->assertOk()
            ->assertExactJson([['id' => $massage, 'name' => 'Massage', 'description' => 'Relaxing therapy']]);

        $this->withHeaders($headers)
            ->get('/api/v1/service_categories?q=therapy')
            ->assertOk()
            ->assertJsonCount(1)
            ->assertJsonPath('0.id', $massage);

        $this->withHeaders($headers)
            ->get('/api/v1/service_categories?q=ircu')
            ->assertOk()
            ->assertJsonCount(1)
            ->assertJsonPath('0.id', $haircut);
    }

    public function test_non_string_query_parameters_are_rejected(): void
    {
        $headers = $this->adminHeaders();

        // 0件のときでも不正な fields 配列を 400 で弾く
        $this->withHeaders($headers)
            ->get('/api/v1/service_categories?fields[]=id')
            ->assertStatus(400)
            ->assertHeader('Content-Type', 'application/json')
            ->assertJson(['message' => 'Invalid query parameter: fields must be a string.']);

        [$haircut] = $this->seedCategories($headers, [['Haircut', null], ['Massage', null]]);

        $this->withHeaders($headers)
            ->get('/api/v1/service_categories?q[]=Hair')
            ->assertStatus(400)
            ->assertHeader('Content-Type', 'application/json')
            ->assertJson(['message' => 'Invalid query parameter: q must be a string.']);

        $this->withHeaders($headers)
            ->get('/api/v1/service_categories?sort[]=-name')
            ->assertStatus(400)
            ->assertHeader('Content-Type', 'application/json')
            ->assertJson(['message' => 'Invalid query parameter: sort must be a string.']);

        $this->withHeaders($headers)
            ->get("/api/v1/service_categories/{$haircut}?fields[]=id")
            ->assertStatus(400)
            ->assertHeader('Content-Type', 'application/json')
            ->assertJson(['message' => 'Invalid query parameter: fields must be a string.']);
    }

    public function test_sort_tokens_with_and_without_prefix(): void
    {
        $headers = $this->adminHeaders();
        [$haircut, $massage, $consultation, $extra] = $this->seedCategories($headers, [
            ['Haircut', 'b'],
            ['Massage', 'a'],
            ['Consultation', 'b'],
            ['Extra', 'c'],
        ]);

        // 接頭辞なしは昇順
        $this->withHeaders($headers)
            ->get('/api/v1/service_categories?sort=name')
            ->assertOk()
            ->assertJsonPath('*.id', [$consultation, $extra, $haircut, $massage]);

        // 空のトークンは飛ばして次へ進み、前後の空白は無視する
        $this->withHeaders($headers)
            ->get('/api/v1/service_categories?sort=description,,%20-id')
            ->assertOk()
            ->assertJsonPath('*.id', [$massage, $consultation, $haircut, $extra]);
    }

    public function test_pagination_defaults_and_non_numeric_values(): void
    {
        $headers = $this->adminHeaders();
        $rows = [];
        for ($i = 1; $i <= 21; $i++) {
            $rows[] = [sprintf('Category %02d', $i), null];
        }
        $ids = $this->seedCategories($headers, $rows);

        // 既定の length は 20
        $this->withHeaders($headers)
            ->get('/api/v1/service_categories?sort=id')
            ->assertOk()
            ->assertJsonPath('*.id', array_slice($ids, 0, 20));

        $this->withHeaders($headers)
            ->get('/api/v1/service_categories?sort=id&page=2')
            ->assertOk()
            ->assertJsonPath('*.id', [$ids[20]]);

        // page=2, length=2 は 3 件目から
        $this->withHeaders($headers)
            ->get('/api/v1/service_categories?sort=id&page=2&length=2')
            ->assertOk()
            ->assertJsonPath('*.id', [$ids[2], $ids[3]]);

        // 数値でない値は int にして丸める（length=0 -> 1、page=0 -> 1）
        $this->withHeaders($headers)
            ->get('/api/v1/service_categories?sort=id&page=abc&length=abc')
            ->assertOk()
            ->assertJsonPath('*.id', [$ids[0]]);
    }

    public function test_validation_rejects_missing_or_empty_name_on_store_and_update(): void
    {
        $headers = $this->adminHeaders();

        $this->withHeaders($headers)
            ->postJson('/api/v1/service_categories', ['description' => 'missing'])
            ->assertStatus(400)
            ->assertHeader('Content-Type', 'application/json')
            ->assertExactJson([
                'message' => 'Not all required fields are provided: name is required.',
            ]);

        $this->withHeaders($headers)
            ->postJson('/api/v1/service_categories', ['name' => ''])
            ->assertStatus(400)
            ->assertJson(['message' => 'Not all required fields are provided: name is required.']);

        $this->withHeaders($headers)
            ->postJson('/api/v1/service_categories', ['name' => 123])
            ->assertStatus(400)
            ->assertJson(['message' => 'Not all required fields are provided: name is required.']);

        $this->withHeaders($headers)
            ->post('/api/v1/service_categories')
            ->assertStatus(400)
            ->assertJson(['message' => 'Not all required fields are provided: name is required.']);

        $this->withHeaders($headers)
            ->postJson('/api/v1/service_categories', ['name' => '   ', 'description' => 'blank'])
            ->assertStatus(400)
            ->assertHeader('Content-Type', 'application/json')
            ->assertExactJson([
                'message' => 'Not all required fields are provided: name is required.',
            ]);

        $cat = $this->withHeaders($headers)
            ->postJson('/api/v1/service_categories', ['name' => 'Valid'])
            ->assertStatus(201)
            ->json();

        $this->withHeaders($headers)
            ->putJson("/api/v1/service_categories/{$cat['id']}", ['name' => ''])
            ->assertStatus(400)
            ->assertJson(['message' => 'Not all required fields are provided: name is required.']);

        $this->withHeaders($headers)
            ->putJson("/api/v1/service_categories/{$cat['id']}", ['name' => null])
            ->assertStatus(400)
            ->assertJson(['message' => 'Not all required fields are provided: name is required.']);

        $this->withHeaders($headers)
            ->putJson("/api/v1/service_categories/{$cat['id']}", ['name' => 123])
            ->assertStatus(400)
            ->assertJson(['message' => 'Not all required fields are provided: name is required.']);

        $this->withHeaders($headers)
            ->putJson("/api/v1/service_categories/{$cat['id']}", ['name' => '   '])
            ->assertStatus(400)
            ->assertJson(['message' => 'Not all required fields are provided: name is required.']);

        $this->assertSame('Valid', ServiceCategory::query()->find($cat['id'])->name);
    }

    public function test_validation_rejects_overlong_name_and_non_string_description(): void
    {
        $headers = $this->adminHeaders();

        $maxAsciiName = str_repeat('a', 255);
        $overlongAsciiName = str_repeat('a', 256);
        $maxMultibyteName = str_repeat('あ', 255);
        $overlongMultibyteName = str_repeat('あ', 256);

        // 255 文字ちょうど（ASCII・マルチバイト）は作成できる
        $createdAscii = $this->withHeaders($headers)
            ->postJson('/api/v1/service_categories', ['name' => $maxAsciiName, 'description' => 'ok'])
            ->assertStatus(201)
            ->assertJsonPath('name', $maxAsciiName)
            ->json();

        $this->withHeaders($headers)
            ->postJson('/api/v1/service_categories', ['name' => $maxMultibyteName, 'description' => null])
            ->assertStatus(201)
            ->assertJsonPath('name', $maxMultibyteName);

        // 256 文字以上は 400 で弾く
        $this->withHeaders($headers)
            ->postJson('/api/v1/service_categories', ['name' => $overlongAsciiName])
            ->assertStatus(400)
            ->assertHeader('Content-Type', 'application/json')
            ->assertExactJson(['message' => 'Invalid field: name must be at most 255 characters.']);

        $this->withHeaders($headers)
            ->postJson('/api/v1/service_categories', ['name' => $overlongMultibyteName])
            ->assertStatus(400)
            ->assertExactJson(['message' => 'Invalid field: name must be at most 255 characters.']);

        // description が文字列・null 以外（配列・オブジェクト・数値・真偽値）は 400 で弾く
        foreach ([['a'], ['nested' => 'obj'], 123, true] as $invalidDescription) {
            $this->withHeaders($headers)
                ->postJson('/api/v1/service_categories', ['name' => 'Valid', 'description' => $invalidDescription])
                ->assertStatus(400)
                ->assertHeader('Content-Type', 'application/json')
                ->assertExactJson(['message' => 'Invalid field: description must be a string or null.']);
        }

        // update でも同様に検証し、不正時は既存レコードを保持する
        $this->withHeaders($headers)
            ->putJson("/api/v1/service_categories/{$createdAscii['id']}", ['name' => $overlongAsciiName])
            ->assertStatus(400)
            ->assertExactJson(['message' => 'Invalid field: name must be at most 255 characters.']);

        $this->withHeaders($headers)
            ->putJson("/api/v1/service_categories/{$createdAscii['id']}", ['name' => $overlongMultibyteName])
            ->assertStatus(400)
            ->assertExactJson(['message' => 'Invalid field: name must be at most 255 characters.']);

        foreach ([['a'], ['nested' => 'obj'], 123, false] as $invalidDescription) {
            $this->withHeaders($headers)
                ->putJson("/api/v1/service_categories/{$createdAscii['id']}", ['description' => $invalidDescription])
                ->assertStatus(400)
                ->assertExactJson(['message' => 'Invalid field: description must be a string or null.']);
        }

        $record = ServiceCategory::query()->find($createdAscii['id']);
        $this->assertSame($maxAsciiName, $record->name);
        $this->assertSame('ok', $record->description);

        // update で 255 文字・description=null への更新は通る
        $this->withHeaders($headers)
            ->putJson("/api/v1/service_categories/{$createdAscii['id']}", [
                'name' => $maxMultibyteName,
                'description' => null,
            ])
            ->assertOk()
            ->assertExactJson([
                'id' => $createdAscii['id'],
                'name' => $maxMultibyteName,
                'description' => null,
            ]);
    }

    public function test_non_numeric_id_returns_404(): void
    {
        $headers = $this->adminHeaders();

        $this->withHeaders($headers)
            ->get('/api/v1/service_categories/abc')
            ->assertStatus(404)
            ->assertHeader('Content-Type', 'application/json')
            ->assertJsonStructure(['message']);

        $this->withHeaders($headers)
            ->putJson('/api/v1/service_categories/abc', ['name' => 'Updated'])
            ->assertStatus(404)
            ->assertHeader('Content-Type', 'application/json')
            ->assertJsonStructure(['message']);

        $this->withHeaders($headers)
            ->delete('/api/v1/service_categories/abc')
            ->assertStatus(404)
            ->assertHeader('Content-Type', 'application/json')
            ->assertJsonStructure(['message']);
    }
}
