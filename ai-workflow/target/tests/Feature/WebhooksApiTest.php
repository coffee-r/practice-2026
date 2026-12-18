<?php

namespace Tests\Feature;

use App\Models\User;
use App\Models\Webhook;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Hash;
use Tests\TestCase;

class WebhooksApiTest extends TestCase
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

    public function test_crud_defaults_action_sort_and_validation(): void
    {
        $headers = $this->adminHeaders();

        $this->withHeaders($headers)->get('/api/v1/webhooks')->assertOk()->assertExactJson([]);

        $wh = $this->withHeaders($headers)
            ->postJson('/api/v1/webhooks', [
                'name' => 'Hook 1',
                'url' => 'https://example.org/hook',
                'actions' => 'appointment_save',
                'secretHeader' => 'X-My-Secret',
                'secretToken' => 'abc',
                'isSslVerified' => false,
                'notes' => 'note',
            ])
            ->assertStatus(201)
            ->assertJson([
                'name' => 'Hook 1',
                'secretHeader' => 'X-My-Secret',
                'isSslVerified' => false,
            ])
            ->json();

        $wh2 = $this->withHeaders($headers)
            ->postJson('/api/v1/webhooks', [
                'name' => 'Hook 2',
                'url' => 'http://example.org/hook2',
            ])
            ->assertStatus(201)
            ->assertJson([
                'secretHeader' => 'X-Ea-Token',
                'isSslVerified' => true,
            ])
            ->json();

        $this->withHeaders($headers)->get("/api/v1/webhooks/{$wh['id']}?fields=id,name")->assertOk()->assertExactJson(['id' => $wh['id'], 'name' => 'Hook 1']);

        // Both 'action' and 'actions' sort safely without 500
        $this->withHeaders($headers)->get('/api/v1/webhooks?q=Hook 1&sort=action')->assertOk()->assertJsonCount(1);

        $this->withHeaders($headers)
            ->putJson("/api/v1/webhooks/{$wh['id']}", ['name' => 'Hook 1 v2', 'isSslVerified' => true])
            ->assertOk()
            ->assertJson(['name' => 'Hook 1 v2', 'isSslVerified' => true]);

        // Validation
        $invalid = [
            [['url' => 'https://example.org'], 'Not all required fields are provided.'],
            [['name' => '  ', 'url' => 'https://example.org'], 'Not all required fields are provided.'],
            [['name' => 123, 'url' => 'https://example.org'], 'Not all required fields are provided.'],
            [['name' => 'H'], 'Not all required fields are provided.'],
            [['name' => 'H', 'url' => '   '], 'Not all required fields are provided.'],
            [['name' => 'H', 'url' => 123], 'Not all required fields are provided.'],
            [['name' => 'H', 'url' => 'not-a-url'], 'The provided URL is invalid: not-a-url'],
            [['name' => 'H', 'url' => 'ftp://example.org'], 'URL scheme not allowed.'],
            [['name' => 'H', 'url' => 'ftp://http://example.org'], 'URL scheme not allowed.'],
            [['name' => 'H', 'url' => 'https://example.org', 'secretHeader' => 'bad header'], 'The provided secret header is not a valid HTTP header name.'],
        ];
        foreach ($invalid as [$p, $msg]) {
            $this->withHeaders($headers)
                ->postJson('/api/v1/webhooks', $p)
                ->assertStatus(400)
                ->assertJson(['success' => false, 'message' => $msg]);
        }

        $this->withHeaders($headers)->putJson("/api/v1/webhooks/{$wh['id']}", ['url' => 'ftp://bad'])->assertStatus(400);

        $this->withHeaders($headers)->delete("/api/v1/webhooks/{$wh2['id']}")->assertStatus(204)->assertContent('');
        $this->withHeaders($headers)->get("/api/v1/webhooks/{$wh2['id']}")->assertStatus(404);
        $this->withHeaders($headers)->putJson("/api/v1/webhooks/{$wh2['id']}", ['name' => 'X'])->assertStatus(404);
        $this->withHeaders($headers)->delete("/api/v1/webhooks/{$wh2['id']}")->assertStatus(404);
        $this->assertNull(Webhook::query()->find($wh2['id']));
    }

    public function test_full_response_shape_and_edge_inputs(): void
    {
        $headers = $this->adminHeaders();

        // Full response shape on create; truthy non-boolean isSslVerified is cast to bool before saving.
        $wh = $this->withHeaders($headers)
            ->postJson('/api/v1/webhooks', [
                'name' => 'Shape',
                'url' => 'HTTPS://example.org/upper',
                'actions' => 'appointment_save',
                'secretHeader' => null,
                'secretToken' => 'tok',
                'isSslVerified' => 'abc',
                'notes' => 'n',
            ])
            ->assertStatus(201)
            ->json();

        $this->assertSame([
            'id' => $wh['id'],
            'name' => 'Shape',
            'url' => 'HTTPS://example.org/upper',
            'actions' => 'appointment_save',
            'secretHeader' => null,
            'secretToken' => 'tok',
            'isSslVerified' => true,
            'notes' => 'n',
        ], $wh);

        $this->withHeaders($headers)
            ->putJson("/api/v1/webhooks/{$wh['id']}", ['isSslVerified' => 'xyz'])
            ->assertOk()
            ->assertJson(['isSslVerified' => true]);

        $this->assertTrue(Webhook::query()->find($wh['id'])->is_ssl_verified);
    }

    public function test_model_casts_ssl_flag_to_bool(): void
    {
        $wh = new Webhook(['is_ssl_verified' => 1]);

        $this->assertTrue($wh->is_ssl_verified);
        $this->assertFalse((new Webhook(['is_ssl_verified' => 0]))->is_ssl_verified);
    }
}
