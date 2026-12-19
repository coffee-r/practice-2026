<?php

namespace App\Http\Controllers\Api\V1;

use App\Http\Controllers\Controller;
use App\Models\BlockedPeriod;
use App\UseCases\Shared\ApiQuery;
use DateTimeImmutable;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Response;

class BlockedPeriodController extends Controller
{
    private const array SORTABLE = [
        'id' => 'id',
        'name' => 'name',
        'start' => 'start_datetime',
        'end' => 'end_datetime',
        'notes' => 'notes',
    ];

    public function index(Request $request): JsonResponse
    {
        $items = ApiQuery::apply(
            BlockedPeriod::query(),
            $request,
            ['name', 'notes'],
            self::SORTABLE,
        );

        $payload = $items
            ->map(fn (BlockedPeriod $bp) => ApiQuery::project($bp->toApiArray(), $request))
            ->values()
            ->all();

        return response()->json($payload);
    }

    public function show(Request $request, int $id): JsonResponse|Response
    {
        $bp = BlockedPeriod::query()->find($id);
        if ($bp === null) {
            return ApiQuery::notFound();
        }

        return response()->json(ApiQuery::project($bp->toApiArray(), $request));
    }

    public function store(Request $request): JsonResponse
    {
        $data = $request->json()->all();
        $mapped = [
            'name' => $data['name'] ?? null,
            'start_datetime' => $data['start'] ?? null,
            'end_datetime' => $data['end'] ?? null,
            'notes' => $data['notes'] ?? null,
        ];

        if ($error = $this->validatePayload($mapped)) {
            return ApiQuery::error($error);
        }

        $bp = BlockedPeriod::query()->create($mapped);

        return response()->json($bp->toApiArray(), 201);
    }

    public function update(Request $request, int $id): JsonResponse|Response
    {
        $bp = BlockedPeriod::query()->find($id);
        if ($bp === null) {
            return ApiQuery::notFound();
        }

        $data = $request->json()->all();
        $mapped = [
            'name' => array_key_exists('name', $data) ? $data['name'] : $bp->name,
            'start_datetime' => array_key_exists('start', $data) ? $data['start'] : $bp->start_datetime,
            'end_datetime' => array_key_exists('end', $data) ? $data['end'] : $bp->end_datetime,
            'notes' => array_key_exists('notes', $data) ? $data['notes'] : $bp->notes,
        ];

        if ($error = $this->validatePayload($mapped)) {
            return ApiQuery::error($error);
        }

        $bp->update($mapped);

        return response()->json($bp->fresh()->toApiArray());
    }

    public function destroy(int $id): JsonResponse|Response
    {
        $bp = BlockedPeriod::query()->find($id);
        if ($bp === null) {
            return ApiQuery::notFound();
        }

        $bp->delete();

        return response('', 204);
    }

    /**
     * @param  array<string, mixed>  $payload
     */
    private function validatePayload(array $payload): ?string
    {
        $name = $payload['name'] ?? null;
        $start = $payload['start_datetime'] ?? null;
        $end = $payload['end_datetime'] ?? null;

        if (! is_string($name) || trim($name) === '' || ! is_string($start) || $start === '' || ! is_string($end) || $end === '') {
            return 'Not all required fields are provided.';
        }

        $startDt = DateTimeImmutable::createFromFormat('Y-m-d H:i:s', $start);
        $endDt = DateTimeImmutable::createFromFormat('Y-m-d H:i:s', $end);

        if (! $startDt || $startDt->format('Y-m-d H:i:s') !== $start || ! $endDt || $endDt->format('Y-m-d H:i:s') !== $end) {
            return 'The blocked-period start or end date time is invalid.';
        }

        if ($startDt >= $endDt) {
            return 'The start must be before the end date time value.';
        }

        return null;
    }
}
