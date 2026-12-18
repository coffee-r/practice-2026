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
}
