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

    public function test_error_builds_standard_json_envelope(): void
    {
        $resp = ApiQuery::error('Bad input', 422);

        $this->assertSame(422, $resp->getStatusCode());
        $this->assertSame(['success' => false, 'message' => 'Bad input'], $resp->getData(true));
    }
}
