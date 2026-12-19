<?php

namespace Tests\Unit;

use App\Models\User;
use App\UseCases\Shared\ApiQuery;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Http\Request;
use Symfony\Component\HttpKernel\Exception\HttpException;
use Tests\TestCase;

class ApiQueryTest extends TestCase
{
    use RefreshDatabase;

    public function test_project_returns_full_record_when_fields_missing_or_blank(): void
    {
        $record = ['id' => 1, 'name' => 'Test', 'description' => 'Desc'];

        $this->assertSame($record, ApiQuery::project($record, Request::create('/api/v1/test')));
        $this->assertSame($record, ApiQuery::project($record, Request::create('/api/v1/test', 'GET', ['fields' => '   '])));
    }

    public function test_project_filters_and_trims_requested_fields(): void
    {
        $record = ['id' => 1, 'name' => 'Test', 'description' => 'Desc'];

        $projected = ApiQuery::project($record, Request::create('/api/v1/test', 'GET', ['fields' => ' id , name ']));

        $this->assertSame(['id' => 1, 'name' => 'Test'], $projected);
    }

    public function test_error_builds_laravel_default_json_error(): void
    {
        $resp = ApiQuery::error('Bad input', 422);

        $this->assertSame(422, $resp->getStatusCode());
        $this->assertSame('application/json', $resp->headers->get('Content-Type'));
        $this->assertSame(['message' => 'Bad input'], $resp->getData(true));
    }

    public function test_error_defaults_to_bad_request(): void
    {
        $resp = ApiQuery::error('Bad input');

        $this->assertSame(400, $resp->getStatusCode());
        $this->assertSame(['message' => 'Bad input'], $resp->getData(true));
    }

    public function test_not_found_returns_laravel_default_json_error(): void
    {
        $resp = ApiQuery::notFound();

        $this->assertSame(404, $resp->getStatusCode());
        $this->assertSame('application/json', $resp->headers->get('Content-Type'));
        $this->assertSame(['message' => 'Not Found'], $resp->getData(true));
    }

    public function test_apply_searches_full_name_substring_and_keeps_later_columns(): void
    {
        $john = User::query()->forceCreate([
            'name' => 'John Doe', 'username' => 'jdoe', 'email' => 'jdoe@example.org',
            'password' => 'x', 'role' => 'customer', 'first_name' => 'John', 'last_name' => 'Doe',
        ]);
        $jane = User::query()->forceCreate([
            'name' => 'Jane Roe', 'username' => 'jroe', 'email' => 'unique-mailbox@example.org',
            'password' => 'x', 'role' => 'customer', 'first_name' => 'Jane', 'last_name' => 'Roe',
        ]);
        $columns = ['raw:full_name', 'email'];
        $search = fn (string $q) => ApiQuery::apply(
            User::query(),
            Request::create('/api/v1/test', 'GET', ['q' => $q, 'sort' => 'id']),
            $columns,
            ['id' => 'id'],
        )->pluck('id')->all();

        // 名と姓をまたぐ部分一致
        $this->assertSame([$john->id], $search('hn D'));
        // raw:full_name の後ろの列も検索する
        $this->assertSame([$jane->id], $search('que-mail'));
        // LIKE ワイルドカード（%、_）はリテラルとして扱う
        $this->assertSame([], $search('%'));
        $this->assertSame([], $search('_'));
    }

    public function test_project_rejects_non_string_fields(): void
    {
        $record = ['id' => 1, 'name' => 'Test'];

        try {
            ApiQuery::project($record, Request::create('/api/v1/test', 'GET', ['fields' => ['id']]));
            $this->fail('Expected HttpException(400) for non-string fields.');
        } catch (HttpException $e) {
            $this->assertSame(400, $e->getStatusCode());
            $this->assertSame('Invalid query parameter: fields must be a string.', $e->getMessage());
        }
    }

    public function test_apply_rejects_non_string_query_parameters(): void
    {
        foreach (['q', 'sort', 'fields'] as $param) {
            try {
                ApiQuery::apply(
                    User::query(),
                    Request::create('/api/v1/test', 'GET', [$param => ['a']]),
                    ['email'],
                    ['id' => 'id'],
                );
                $this->fail("Expected HttpException(400) for non-string {$param}.");
            } catch (HttpException $e) {
                $this->assertSame(400, $e->getStatusCode());
                $this->assertSame("Invalid query parameter: {$param} must be a string.", $e->getMessage());
            }
        }
    }

    public function test_api_exceptions_render_as_laravel_default_json(): void
    {
        $this->get('/api/v1/no_such_route')
            ->assertStatus(404)
            ->assertHeader('Content-Type', 'application/json')
            ->assertJsonStructure(['message']);

        $this->delete('/api/v1/settings')
            ->assertStatus(405)
            ->assertHeader('Content-Type', 'application/json')
            ->assertJsonStructure(['message']);
    }
}
