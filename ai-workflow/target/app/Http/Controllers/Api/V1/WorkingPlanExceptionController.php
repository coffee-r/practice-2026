<?php

namespace App\Http\Controllers\Api\V1;

use App\Http\Controllers\Controller;
use App\Models\User;
use App\Models\WorkingPlanException;
use App\UseCases\Shared\ApiQuery;
use DateTimeImmutable;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Response;

class WorkingPlanExceptionController extends Controller
{
    private const array SORTABLE = [
        'id' => 'id',
        'startDate' => 'start_date',
        'endDate' => 'end_date',
        'startTime' => 'start_time',
        'endTime' => 'end_time',
        'providerId' => 'provider_id',
    ];

    public function index(Request $request): JsonResponse
    {
        $query = WorkingPlanException::query();

        if ($providerId = $request->query('providerId')) {
            $query->where('provider_id', (int) $providerId);
        }

        if ($date = $request->query('date')) {
            $d = (new DateTimeImmutable((string) $date))->format('Y-m-d');
            $query->where('start_date', '<=', $d)->where('end_date', '>=', $d);
        }

        if ($from = $request->query('from')) {
            $query->where('end_date', '>=', (new DateTimeImmutable((string) $from))->format('Y-m-d'));
        }

        if ($till = $request->query('till')) {
            $query->where('start_date', '<=', (new DateTimeImmutable((string) $till))->format('Y-m-d'));
        }

        $items = ApiQuery::apply($query, $request, ['start_date', 'end_date'], self::SORTABLE);

        $payload = $items
            ->map(fn (WorkingPlanException $ex) => ApiQuery::project($ex->toApiArray(), $request))
            ->values()
            ->all();

        return response()->json($payload);
    }

    public function show(Request $request, int $id): JsonResponse|Response
    {
        $ex = WorkingPlanException::query()->find($id);
        if ($ex === null) {
            return ApiQuery::notFound();
        }

        return response()->json(ApiQuery::project($ex->toApiArray(), $request));
    }

    public function store(Request $request): JsonResponse
    {
        $data = $request->json()->all();
        $mapped = [
            'start_date' => $data['startDate'] ?? null,
            'end_date' => $data['endDate'] ?? null,
            'start_time' => $data['startTime'] ?? null,
            'end_time' => $data['endTime'] ?? null,
            'breaks' => array_key_exists('breaks', $data) ? json_encode($data['breaks']) : null,
            'provider_id' => $data['providerId'] ?? null,
        ];

        if ($error = $this->validatePayload($mapped)) {
            return ApiQuery::error($error);
        }

        $ex = WorkingPlanException::query()->create($mapped);

        return response()->json($ex->toApiArray(), 201);
    }

    public function update(Request $request, int $id): JsonResponse|Response
    {
        $ex = WorkingPlanException::query()->find($id);
        if ($ex === null) {
            return ApiQuery::notFound();
        }

        $data = $request->json()->all();
        $mapped = [
            'start_date' => array_key_exists('startDate', $data) ? $data['startDate'] : $ex->start_date,
            'end_date' => array_key_exists('endDate', $data) ? $data['endDate'] : $ex->end_date,
            'start_time' => array_key_exists('startTime', $data) ? $data['startTime'] : $ex->start_time,
            'end_time' => array_key_exists('endTime', $data) ? $data['endTime'] : $ex->end_time,
            'breaks' => array_key_exists('breaks', $data) ? json_encode($data['breaks']) : $ex->breaks,
            'provider_id' => array_key_exists('providerId', $data) ? $data['providerId'] : $ex->provider_id,
        ];

        if ($error = $this->validatePayload($mapped)) {
            return ApiQuery::error($error);
        }

        $ex->update($mapped);

        return response()->json($ex->fresh()->toApiArray());
    }

    public function destroy(int $id): JsonResponse|Response
    {
        $ex = WorkingPlanException::query()->find($id);
        if ($ex === null) {
            return ApiQuery::notFound();
        }

        $ex->delete();

        return response('', 204);
    }

    /**
     * @param  array<string, mixed>  $payload
     */
    private function validatePayload(array $payload): ?string
    {
        $startDate = $payload['start_date'] ?? null;
        $endDate = $payload['end_date'] ?? null;
        $providerId = $payload['provider_id'] ?? null;

        if (! is_string($startDate) || $startDate === '' || ! is_string($endDate) || $endDate === '' || empty($providerId)) {
            return 'Not all required fields are provided.';
        }

        $sDt = DateTimeImmutable::createFromFormat('Y-m-d', $startDate);
        $eDt = DateTimeImmutable::createFromFormat('Y-m-d', $endDate);
        if (! $sDt || $sDt->format('Y-m-d') !== $startDate) {
            return 'Invalid start_date format, expected Y-m-d';
        }
        if (! $eDt || $eDt->format('Y-m-d') !== $endDate) {
            return 'Invalid end_date format, expected Y-m-d';
        }

        if ($sDt > $eDt) {
            return 'Start date must be before or equal to end date.';
        }

        $startTime = $payload['start_time'] ?? null;
        $endTime = $payload['end_time'] ?? null;
        if (! empty($startTime) && ! empty($endTime) && $startTime > $endTime) {
            return 'Start time must be before end time.';
        }

        if (! User::query()->where('role', 'provider')->where('id', $providerId)->exists()) {
            return 'The provided working plan exception provider ID was not found in the database: ' . $providerId;
        }

        return null;
    }
}
