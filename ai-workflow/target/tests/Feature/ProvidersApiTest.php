<?php

namespace Tests\Feature;

use App\Models\Service;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Hash;
use Tests\TestCase;

class ProvidersApiTest extends TestCase
{
    use RefreshDatabase;

    private function seedAdminAndService(): array
    {
        User::query()->create([
            'name' => 'Admin',
            'username' => 'administrator',
            'email' => 'admin@example.org',
            'password' => Hash::make('administrator'),
            'role' => 'admin',
        ]);
        $svc = Service::query()->create(['name' => 'Service']);

        return [
            'headers' => [
                'Authorization' => 'Basic ' . base64_encode('administrator:administrator'),
                'Accept' => 'application/json',
            ],
            'serviceId' => $svc->id,
        ];
    }

    public function test_crud_services_working_plan_and_validation(): void
    {
        ['headers' => $headers, 'serviceId' => $sid] = $this->seedAdminAndService();

        $prov = $this->withHeaders($headers)
            ->postJson('/api/v1/providers', [
                'firstName' => 'Dr',
                'lastName' => 'Strange',
                'email' => 'strange@example.org',
                'isPrivate' => true,
                'services' => [$sid],
                'settings' => [
                    'username' => 'dr_strange',
                    'password' => 'secret123',
                    'googleSync' => true,
                    'caldavSync' => false,
                    'syncFutureDays' => 60,
                    'syncPastDays' => 15,
                    'workingPlan' => ['monday' => ['start' => '10:00', 'end' => '17:00', 'breaks' => []]],
                    'workingPlanExceptions' => [],
                ],
            ])
            ->assertStatus(201)
            ->assertJson([
                'firstName' => 'Dr',
                'isPrivate' => true,
                'services' => [$sid],
                'settings' => [
                    'username' => 'dr_strange',
                    'googleSync' => true,
                    'caldavSync' => false,
                    'syncFutureDays' => 60,
                    'syncPastDays' => 15,
                    'workingPlan' => ['monday' => ['start' => '10:00', 'end' => '17:00', 'breaks' => []]],
                ],
            ])
            ->json();

        $this->withHeaders($headers)->get("/api/v1/providers/{$prov['id']}?fields=id,services")->assertOk()->assertExactJson(['id' => $prov['id'], 'services' => [$sid]]);
        $this->withHeaders($headers)->get('/api/v1/providers?q=Strange')->assertOk()->assertJsonCount(1);

        // Create provider with minimal settings to verify defaults
        $defProv = $this->withHeaders($headers)
            ->postJson('/api/v1/providers', [
                'firstName' => 'Min',
                'lastName' => 'Prov',
                'email' => 'minprov@example.org',
                'settings' => ['username' => 'min_prov', 'password' => 'secret123'],
            ])
            ->assertStatus(201)
            ->assertJson([
                'isPrivate' => false,
                'services' => [],
                'settings' => [
                    'username' => 'min_prov',
                    'notifications' => true,
                    'calendarView' => 'default',
                    'googleSync' => false,
                    'caldavSync' => false,
                    'syncPastDays' => 30,
                    'syncFutureDays' => 90,
                ],
            ])
            ->json();
        $this->withHeaders($headers)->delete("/api/v1/providers/{$defProv['id']}")->assertStatus(204);

        $this->withHeaders($headers)
            ->putJson("/api/v1/providers/{$prov['id']}", ['isPrivate' => false, 'services' => []])
            ->assertOk()
            ->assertJson([
                'isPrivate' => false,
                'services' => [],
                'settings' => ['username' => 'dr_strange', 'googleSync' => true, 'syncPastDays' => 15, 'syncFutureDays' => 60],
            ]);

        // Validation
        $this->withHeaders($headers)->postJson('/api/v1/providers', ['firstName' => 'B', 'lastName' => 'P', 'email' => 'b1@e.org', 'services' => 'bad', 'settings' => ['username' => 'p1', 'password' => 'secret123']])->assertStatus(400);
        $this->withHeaders($headers)->postJson('/api/v1/providers', ['firstName' => 'B', 'lastName' => 'P', 'email' => 'b2@e.org', 'services' => ['abc'], 'settings' => ['username' => 'p2', 'password' => 'secret123']])->assertStatus(400);
        $this->withHeaders($headers)->postJson('/api/v1/providers', ['firstName' => 'B', 'lastName' => 'P', 'email' => 'b3@e.org', 'services' => [9999], 'settings' => ['username' => 'p3', 'password' => 'secret123']])->assertStatus(400);
        $this->withHeaders($headers)->postJson('/api/v1/providers', ['firstName' => 'B', 'email' => 'b4@e.org', 'settings' => ['username' => 'p4', 'password' => 'secret123']])->assertStatus(400);
        $this->withHeaders($headers)->putJson("/api/v1/providers/{$prov['id']}", ['services' => [9999]])->assertStatus(400);
        $this->withHeaders($headers)->putJson("/api/v1/providers/{$prov['id']}", ['email' => 'bad'])->assertStatus(400);

        $this->withHeaders($headers)->delete("/api/v1/providers/{$prov['id']}")->assertStatus(204);
        $this->withHeaders($headers)->get("/api/v1/providers/{$prov['id']}")->assertStatus(404);
        $this->withHeaders($headers)->putJson("/api/v1/providers/{$prov['id']}", ['firstName' => 'X'])->assertStatus(404);
        $this->withHeaders($headers)->delete("/api/v1/providers/{$prov['id']}")->assertStatus(404);
    }

    public function test_services_are_deduplicated_cast_and_replaced_only_when_given(): void
    {
        ['headers' => $headers, 'serviceId' => $sid] = $this->seedAdminAndService();
        $sid2 = Service::query()->create(['name' => 'Second'])->id;

        // 重複と数値文字列は1つの整数 ID にまとまる
        $prov = $this->withHeaders($headers)
            ->postJson('/api/v1/providers', [
                'firstName' => 'Dup',
                'lastName' => 'Prov',
                'email' => 'dup@example.org',
                'services' => [$sid, $sid, "{$sid}.0"],
                'settings' => ['username' => 'dup_prov', 'password' => 'secret123'],
            ])
            ->assertStatus(201)
            ->assertJsonPath('services', [$sid])
            ->assertJsonPath('timezone', 'UTC')
            ->assertJsonPath('language', 'english')
            ->json();
        $id = $prov['id'];

        // services を送らない更新は割り当てを変えず、設定は保存される
        $this->withHeaders($headers)
            ->putJson("/api/v1/providers/{$id}", ['settings' => ['syncPastDays' => 7]])
            ->assertOk()
            ->assertJsonPath('services', [$sid])
            ->assertJsonPath('settings.syncPastDays', 7);
        $this->withHeaders($headers)->get("/api/v1/providers/{$id}")
            ->assertOk()
            ->assertJsonPath('settings.syncPastDays', 7)
            ->assertJsonPath('settings.username', 'dup_prov');

        // services を送る更新は置き換える（重複と数値文字列もまとまる）
        $this->withHeaders($headers)
            ->putJson("/api/v1/providers/{$id}", ['services' => [$sid2, (string) $sid2, "{$sid2}.0"]])
            ->assertOk()
            ->assertJsonPath('services', [$sid2]);
        $this->withHeaders($headers)
            ->putJson("/api/v1/providers/{$id}", ['services' => []])
            ->assertOk()
            ->assertJsonPath('services', []);
        $this->withHeaders($headers)->get("/api/v1/providers/{$id}?fields=services")
            ->assertOk()
            ->assertExactJson(['services' => []]);

        // 一覧にも設定とサービスが載る
        $this->withHeaders($headers)
            ->putJson("/api/v1/providers/{$id}", ['services' => [$sid]])
            ->assertOk();
        $this->withHeaders($headers)->get('/api/v1/providers?q=Dup')
            ->assertOk()
            ->assertJsonPath('0.services', [$sid])
            ->assertJsonPath('0.settings.username', 'dup_prov');

        // 数値でない ID と存在しない ID はメッセージが違う
        $this->withHeaders($headers)
            ->putJson("/api/v1/providers/{$id}", ['services' => [$sid, 'abc']])
            ->assertStatus(400)
            ->assertJsonPath('message', 'The provided provider services are invalid.');
        $this->withHeaders($headers)
            ->putJson("/api/v1/providers/{$id}", ['services' => 'bad'])
            ->assertStatus(400)
            ->assertJsonPath('message', 'The provided provider services are invalid.');
        $this->withHeaders($headers)
            ->putJson("/api/v1/providers/{$id}", ['services' => [$sid, 9999]])
            ->assertStatus(400)
            ->assertJsonPath('message', 'The provided provider services were not found in the database.');
        $this->withHeaders($headers)->get("/api/v1/providers/{$id}")
            ->assertOk()
            ->assertJsonPath('services', [$sid]);
    }
}
