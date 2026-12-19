<?php

namespace Tests\Feature;

use App\Models\ServiceCategory;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Hash;
use Tests\TestCase;

/**
 * 管理画面のサービスカテゴリの AJAX（/service_categories/*）。
 * ゴールデンはまだ未ログインとメソッド違いしか照合できないので、ログイン後はここで守る。
 */
class BackendServiceCategoriesTest extends TestCase
{
    use RefreshDatabase;

    private function user(string $role): User
    {
        return User::query()->create([
            'name' => ucfirst($role),
            'username' => $role.'1',
            'email' => $role.'@example.org',
            'password' => Hash::make('secret'),
            'role' => $role,
        ]);
    }

    private function admin(): static
    {
        return $this->actingAs($this->user('admin'));
    }

    public function test_guest_and_non_admin_are_forbidden(): void
    {
        $this->getJson('/service_categories/find?service_category_id=1')
            ->assertStatus(403)
            ->assertExactJson(['success' => false, 'message' => 'Forbidden']);

        $this->actingAs($this->user('provider'))
            ->postJson('/service_categories/search', [])
            ->assertStatus(403)
            ->assertExactJson(['success' => false, 'message' => 'Forbidden']);
    }

    public function test_wrong_method_is_405(): void
    {
        $this->getJson('/service_categories/search')
            ->assertStatus(405)
            ->assertJson(['success' => false]);
        $this->postJson('/service_categories/find', ['service_category_id' => 1])
            ->assertStatus(405);
    }

    public function test_store_find_update_destroy(): void
    {
        $this->admin();

        $id = $this->postJson('/service_categories/store', [
            'service_category' => ['name' => 'Haircut', 'description' => 'All styles', 'extra' => 'ignored'],
        ])->assertOk()->assertJson(['success' => true])->json('id');

        $this->assertIsInt($id);
        $this->getJson("/service_categories/find?service_category_id={$id}")
            ->assertOk()
            ->assertJson(['id' => $id, 'name' => 'Haircut', 'description' => 'All styles'])
            ->assertJsonStructure(['id', 'name', 'description', 'create_datetime', 'update_datetime']);

        $this->postJson('/service_categories/update', ['service_category' => ['id' => $id, 'name' => 'Renamed']])
            ->assertOk()
            ->assertExactJson(['success' => true, 'id' => $id]);
        $this->assertSame('Renamed', ServiceCategory::query()->find($id)->name);
        $this->assertSame('All styles', ServiceCategory::query()->find($id)->description);

        // store に既存の id を付けると更新になる（legacy の save と同じ）
        $this->postJson('/service_categories/store', ['service_category' => ['id' => $id, 'name' => 'Again']])
            ->assertOk()
            ->assertExactJson(['success' => true, 'id' => $id]);
        $this->assertSame(1, ServiceCategory::query()->count());

        $this->postJson('/service_categories/destroy', ['service_category_id' => $id])
            ->assertOk()
            ->assertExactJson(['success' => true]);
        $this->assertSame(0, ServiceCategory::query()->count());
    }

    public function test_save_errors_are_400(): void
    {
        $this->admin();

        $this->postJson('/service_categories/store', ['service_category' => 'x'])
            ->assertStatus(400)
            ->assertExactJson(['success' => false, 'message' => "Request parameter 'service_category' must be of type array."]);

        // 許した項目（id, name, description）だけがメッセージに出る
        $this->postJson('/service_categories/store', ['service_category' => ['description' => 'd', 'extra' => 'x']])
            ->assertStatus(400)
            ->assertExactJson([
                'success' => false,
                'message' => 'Not all required fields are provided: '.print_r(['description' => 'd'], true),
            ]);

        $this->postJson('/service_categories/update', ['service_category' => ['id' => 999, 'name' => 'n']])
            ->assertStatus(400)
            ->assertExactJson([
                'success' => false,
                'message' => 'The provided service-category ID does not exist in the database: 999',
            ]);
        $this->assertSame(0, ServiceCategory::query()->count());
    }

    public function test_find_and_destroy_id_errors_are_400(): void
    {
        $this->admin();

        foreach (['0', '-1', '1.5'] as $id) {
            $this->getJson("/service_categories/find?service_category_id={$id}")
                ->assertStatus(400)
                ->assertExactJson(['success' => false, 'message' => 'Invalid service category ID provided.']);
        }
        $this->getJson('/service_categories/find?service_category_id=abc')
            ->assertStatus(400)
            ->assertExactJson(['success' => false, 'message' => "Request parameter 'service_category_id' must be of type numeric."]);
        $this->getJson('/service_categories/find?service_category_id=5')
            ->assertStatus(400)
            ->assertExactJson([
                'success' => false,
                'message' => 'The provided service-category ID was not found in the database: 5',
            ]);
        $this->postJson('/service_categories/destroy', ['service_category_id' => 5])
            ->assertStatus(400);
    }

    public function test_search_returns_at_most_1000_by_default(): void
    {
        $this->admin();
        $now = now();
        ServiceCategory::query()->insert(array_map(
            fn (int $i) => ['name' => "C{$i}", 'created_at' => $now, 'updated_at' => $now],
            range(1, 1001),
        ));

        $this->postJson('/service_categories/search', [])->assertOk()->assertJsonCount(1000);
        $this->postJson('/service_categories/search', ['limit' => 1001])->assertOk()->assertJsonCount(1001);
        $this->postJson('/service_categories/search', ['offset' => 999])->assertOk()->assertJsonCount(2);
    }

    public function test_search_filters_orders_and_pages(): void
    {
        $this->admin();
        ServiceCategory::query()->create(['name' => 'Beta', 'description' => 'hair']);
        ServiceCategory::query()->create(['name' => 'Alpha', 'description' => 'nails']);
        ServiceCategory::query()->create(['name' => 'Gamma', 'description' => 'hair color']);

        $names = fn (array $body) => array_column($this->postJson('/service_categories/search', $body)->assertOk()->json(), 'name');

        $this->assertSame(['Alpha', 'Beta', 'Gamma'], $names(['order_by' => 'name ASC']));
        $this->assertSame(['Gamma', 'Beta', 'Alpha'], $names(['order_by' => 'name desc']));
        $this->assertSame(['Beta', 'Gamma'], $names(['keyword' => 'hair', 'order_by' => 'name']));
        $this->assertSame(['Alpha'], $names(['keyword' => 'alp']));
        $this->assertSame(['Alpha'], $names(['order_by' => 'name', 'limit' => 0]));
        $this->assertSame(['Beta', 'Gamma'], $names(['order_by' => 'name', 'offset' => 1]));
        $this->assertSame(['Alpha', 'Beta'], $names(['order_by' => 'name', 'offset' => -5, 'limit' => 2]));
        // 知らない列は飛ばす（legacy の quote_order_by）。2つ目の列は効く
        $this->assertSame(['Gamma', 'Alpha', 'Beta'], $names(['order_by' => 'bogus; drop, id DESC']));
        $this->assertSame(['Beta', 'Alpha', 'Gamma'], $names(['order_by' => 'id']));

        // 2つ目の列も効く
        ServiceCategory::query()->create(['name' => 'Delta', 'description' => 'hair']);
        $this->assertSame(['Delta', 'Beta', 'Gamma', 'Alpha'], $names(['order_by' => 'description ASC, name DESC']));
        $this->assertSame(['Beta', 'Delta', 'Gamma', 'Alpha'], $names(['order_by' => 'description ASC, name ASC']));

        $this->postJson('/service_categories/search', ['keyword' => ['x']])
            ->assertStatus(400)
            ->assertExactJson(['success' => false, 'message' => "Request parameter 'keyword' must be of type string."]);
        $this->postJson('/service_categories/search', ['limit' => 'x'])
            ->assertStatus(400)
            ->assertExactJson(['success' => false, 'message' => "Request parameter 'limit' must be of type numeric."]);
    }
}
