<?php

namespace Tests\Unit;

use App\Support\ApiQuery;
use Illuminate\Http\Request;
use Tests\TestCase;

class ApiQueryTest extends TestCase
{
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

    public function test_error_builds_rfc9457_problem_details(): void
    {
        $resp = ApiQuery::error('Bad input', 422);

        $this->assertSame(422, $resp->getStatusCode());
        $this->assertSame('application/problem+json', $resp->headers->get('Content-Type'));
        $this->assertSame([
            'type' => 'about:blank',
            'title' => 'Unprocessable Content',
            'status' => 422,
            'detail' => 'Bad input',
        ], $resp->getData(true));
    }

    public function test_error_defaults_to_bad_request(): void
    {
        $resp = ApiQuery::error('Bad input');

        $this->assertSame(400, $resp->getStatusCode());
        $this->assertSame('Bad Request', $resp->getData(true)['title']);
    }

    public function test_not_found_omits_detail(): void
    {
        $resp = ApiQuery::notFound();

        $this->assertSame(404, $resp->getStatusCode());
        $this->assertSame('application/problem+json', $resp->headers->get('Content-Type'));
        $this->assertSame(['type' => 'about:blank', 'title' => 'Not Found', 'status' => 404], $resp->getData(true));
    }

    public function test_problem_omits_empty_detail_and_handles_unknown_status(): void
    {
        $this->assertSame(
            ['type' => 'about:blank', 'title' => 'Unknown Error', 'status' => 599],
            ApiQuery::problem(599, '')->getData(true),
        );
    }

    public function test_api_exceptions_render_as_problem_details(): void
    {
        $this->get('/api/v1/no_such_route')
            ->assertStatus(404)
            ->assertHeader('Content-Type', 'application/problem+json')
            ->assertJson(['type' => 'about:blank', 'title' => 'Not Found', 'status' => 404]);
    }
}
