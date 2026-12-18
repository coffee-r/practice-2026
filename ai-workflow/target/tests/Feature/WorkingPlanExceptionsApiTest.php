<?php

namespace Tests\Feature;

use App\Models\User;
use App\Models\WorkingPlanException;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Hash;
use Tests\TestCase;

class WorkingPlanExceptionsApiTest extends TestCase
{
    use RefreshDatabase;

    private function seedAdminAndProvider(): array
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

        return [
            'headers' => [
                'Authorization' => 'Basic ' . base64_encode('administrator:administrator'),
                'Accept' => 'application/json',
            ],
            'providerId' => $provider->id,
        ];
    }

    public function test_crud_filters_and_validation(): void
    {
        ['headers' => $headers, 'providerId' => $pid] = $this->seedAdminAndProvider();

        $ex1 = $this->withHeaders($headers)
            ->postJson('/api/v1/working_plan_exceptions', [
                'startDate' => '2026-12-22',
                'endDate' => '2026-12-23',
                'startTime' => '10:00:00',
                'endTime' => '15:00:00',
                'breaks' => [['start' => '12:00', 'end' => '13:00']],
                'providerId' => $pid,
            ])
            ->assertStatus(201)
            ->assertJson(['startDate' => '2026-12-22', 'providerId' => $pid])
            ->json();

        $ex2 = $this->withHeaders($headers)
            ->postJson('/api/v1/working_plan_exceptions', [
                'startDate' => '2026-12-24',
                'endDate' => '2026-12-24',
                'startTime' => null,
                'endTime' => null,
                'providerId' => $pid,
            ])
            ->assertStatus(201)
            ->assertJson(['breaks' => [], 'startTime' => null])
            ->json();

        $otherProvider = User::query()->create([
            'name' => 'Other Prov',
            'first_name' => 'Other',
            'last_name' => 'Prov',
            'email' => 'other@example.org',
            'password' => Hash::make('secret123'),
            'role' => 'provider',
        ]);
        WorkingPlanException::query()->create([
            'start_date' => '2026-12-22',
            'end_date' => '2026-12-22',
            'provider_id' => $otherProvider->id,
        ]);

        $this->withHeaders($headers)->get("/api/v1/working_plan_exceptions/{$ex1['id']}?fields=id,startDate")->assertOk()->assertExactJson(['id' => $ex1['id'], 'startDate' => '2026-12-22']);
        $this->withHeaders($headers)->get("/api/v1/working_plan_exceptions?providerId={$pid}&date=2026-12-22")->assertOk()->assertJsonCount(1)->assertJsonPath('0.id', $ex1['id']);
        $this->withHeaders($headers)->get("/api/v1/working_plan_exceptions?providerId={$pid}&from=2026-12-24&till=2026-12-24")->assertOk()->assertJsonCount(1)->assertJsonPath('0.id', $ex2['id']);
        $this->withHeaders($headers)->get("/api/v1/working_plan_exceptions?providerId={$pid}&till=2026-12-23")->assertOk()->assertJsonCount(1)->assertJsonPath('0.id', $ex1['id']);
        $this->withHeaders($headers)->get('/api/v1/working_plan_exceptions?q=2026-12-24&sort=-startDate')->assertOk()->assertJsonCount(1);

        $this->withHeaders($headers)
            ->putJson("/api/v1/working_plan_exceptions/{$ex1['id']}", ['endTime' => '16:00:00'])
            ->assertOk()
            ->assertJson(['endTime' => '16:00:00']);

        // Validation
        $invalid = [
            [['endDate' => '2026-12-22', 'providerId' => $pid], 'Not all required fields are provided.'],
            [['startDate' => 123, 'endDate' => '2026-12-22', 'providerId' => $pid], 'Not all required fields are provided.'],
            [['startDate' => '2026-12-22', 'providerId' => $pid], 'Not all required fields are provided.'],
            [['startDate' => '2026-12-22', 'endDate' => 123, 'providerId' => $pid], 'Not all required fields are provided.'],
            [['startDate' => '2026-12-22', 'endDate' => '2026-12-22'], 'Not all required fields are provided.'],
            [['startDate' => 'bad', 'endDate' => '2026-12-22', 'providerId' => $pid], 'Invalid start_date format, expected Y-m-d'],
            [['startDate' => '2026-12-22', 'endDate' => 'bad', 'providerId' => $pid], 'Invalid end_date format, expected Y-m-d'],
            [['startDate' => '2026-12-25', 'endDate' => '2026-12-22', 'providerId' => $pid], 'Start date must be before or equal to end date.'],
            [['startDate' => '2026-12-22', 'endDate' => '2026-12-22', 'startTime' => '16:00:00', 'endTime' => '15:00:00', 'providerId' => $pid], 'Start time must be before end time.'],
            [['startDate' => '2026-12-22', 'endDate' => '2026-12-22', 'providerId' => 9999], 'The provided working plan exception provider ID was not found in the database: 9999'],
        ];
        foreach ($invalid as [$p, $msg]) {
            $this->withHeaders($headers)
                ->postJson('/api/v1/working_plan_exceptions', $p)
                ->assertStatus(400)
                ->assertJson(['success' => false, 'message' => $msg]);
        }

        $this->withHeaders($headers)->putJson("/api/v1/working_plan_exceptions/{$ex1['id']}", ['providerId' => 9999])->assertStatus(400);

        $this->withHeaders($headers)->delete("/api/v1/working_plan_exceptions/{$ex2['id']}")->assertStatus(204);
        $this->withHeaders($headers)->get("/api/v1/working_plan_exceptions/{$ex2['id']}")->assertStatus(404);
        $this->withHeaders($headers)->putJson("/api/v1/working_plan_exceptions/{$ex2['id']}", ['startDate' => '2026-12-25'])->assertStatus(404);
        $this->withHeaders($headers)->delete("/api/v1/working_plan_exceptions/{$ex2['id']}")->assertStatus(404);
        $this->assertNull(WorkingPlanException::query()->find($ex2['id']));
    }
}
