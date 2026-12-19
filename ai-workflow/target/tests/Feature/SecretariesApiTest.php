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

    private function createSecretary(array $headers, array $overrides = []): array
    {
        $n = uniqid();

        return $this->withHeaders($headers)
            ->postJson('/api/v1/secretaries', array_merge([
                'firstName' => 'Sara',
                'lastName' => 'Desk',
                'email' => "sara{$n}@example.org",
                'settings' => ['username' => "sara{$n}", 'password' => 'secret123'],
            ], $overrides))
            ->assertStatus(201)
            ->json();
    }

    public function test_create_applies_defaults_and_persists_settings(): void
    {
        ['headers' => $headers, 'providerId' => $pid] = $this->seedUsers();

        $sec = $this->createSecretary($headers, ['providers' => [$pid]]);

        $this->assertSame('UTC', $sec['timezone']);
        $this->assertSame('english', $sec['language']);
        $this->assertSame([$pid], $sec['providers']);
        $this->assertSame(true, $sec['settings']['notifications']);
        $this->assertSame('default', $sec['settings']['calendarView']);
        $this->assertStringStartsWith('sara', $sec['settings']['username']);

        $user = User::query()->findOrFail($sec['id']);
        $this->assertSame('secretary', $user->role);
        $this->assertTrue(Hash::check('secret123', $user->password));
        $this->assertSame($sec['settings']['username'], UserSetting::query()->where('user_id', $sec['id'])->value('username'));

        $this->withHeaders($headers)->get("/api/v1/secretaries/{$sec['id']}")
            ->assertOk()
            ->assertJsonPath('settings.username', $sec['settings']['username'])
            ->assertJsonPath('providers', [$pid]);
    }

    public function test_provider_ids_are_normalized(): void
    {
        ['headers' => $headers, 'providerId' => $pid] = $this->seedUsers();

        // 重複と数値の文字列は1つの整数 ID にまとめる。
        $sec = $this->createSecretary($headers, ['providers' => [$pid, (string) $pid, "{$pid}.0"]]);
        $this->assertSame([$pid], $sec['providers']);
        $this->assertSame(1, \DB::table('secretaries_providers')->where('secretary_id',$sec['id'])->count());

        $this->withHeaders($headers)
            ->putJson("/api/v1/secretaries/{$sec['id']}", ['providers' => []])
            ->assertOk()
            ->assertJsonPath('providers', []);

        $this->withHeaders($headers)
            ->putJson("/api/v1/secretaries/{$sec['id']}", ['providers' => ["{$pid}.0", $pid]])
            ->assertOk()
            ->assertJsonPath('providers', [$pid]);
    }

    public function test_update_keeps_providers_when_omitted_and_persists_settings(): void
    {
        ['headers' => $headers, 'providerId' => $pid] = $this->seedUsers();
        $sec = $this->createSecretary($headers, ['providers' => [$pid]]);

        $this->withHeaders($headers)
            ->putJson("/api/v1/secretaries/{$sec['id']}", [
                'lastName' => 'Front',
                'settings' => ['username' => 'renamed_sec', 'notifications' => false, 'password' => 'newsecret1'],
            ])
            ->assertOk()
            ->assertJsonPath('lastName', 'Front')
            ->assertJsonPath('providers', [$pid])
            ->assertJsonPath('settings.username', 'renamed_sec')
            ->assertJsonPath('settings.notifications', false);

        $this->assertSame('renamed_sec', UserSetting::query()->where('user_id', $sec['id'])->value('username'));
        $this->assertTrue(Hash::check('newsecret1', User::query()->findOrFail($sec['id'])->password));
    }

    public function test_provider_validation_messages(): void
    {
        ['headers' => $headers, 'providerId' => $pid] = $this->seedUsers();
        $base = ['firstName' => 'Bad', 'lastName' => 'S', 'settings' => ['password' => 'secret123']];

        $this->withHeaders($headers)->postJson('/api/v1/secretaries', $base + ['email' => 'v1@e.org', 'providers' => 'x'])
            ->assertStatus(400)->assertJsonPath('message', 'The provided secretary providers are invalid.');
        $this->withHeaders($headers)->postJson('/api/v1/secretaries', $base + ['email' => 'v2@e.org', 'providers' => [$pid, 'abc']])
            ->assertStatus(400)->assertJsonPath('message', 'The provided secretary providers are invalid.');
        $this->withHeaders($headers)->postJson('/api/v1/secretaries', $base + ['email' => 'v3@e.org', 'providers' => [$pid, 9999]])
            ->assertStatus(400)->assertJsonPath('message', 'The provided secretary providers were not found in the database.');

        $this->assertSame(0, User::query()->where('role', 'secretary')->count());
    }

    public function test_index_eager_loads_relations(): void
    {
        ['headers' => $headers, 'providerId' => $pid] = $this->seedUsers();
        $first = $this->createSecretary($headers, ['providers' => [$pid]]);

        $count = function () use ($headers): int {
            \DB::flushQueryLog();
            \DB::enableQueryLog();
            $this->withHeaders($headers)->get('/api/v1/secretaries')->assertOk();
            $n = count(\DB::getQueryLog());
            \DB::disableQueryLog();

            return $n;
        };

        $one = $count();
        $this->createSecretary($headers, ['providers' => [$pid]]);
        $last = $this->createSecretary($headers);

        $this->assertSame($one, $count());
        // 一覧は並び順を指定していない。PostgreSQL は ORDER BY がないと順番を保証しないので、id で引いて確かめる
        $byId = collect($this->withHeaders($headers)->get('/api/v1/secretaries')
            ->assertOk()
            ->assertJsonCount(3)
            ->json())->keyBy('id');
        $this->assertTrue($byId[$first['id']]['settings']['notifications']);
        $this->assertSame([$pid], $byId[$first['id']]['providers']);
        $this->assertSame([], $byId[$last['id']]['providers']);
    }
}
