<?php

namespace App\Http\Controllers\Api\V1;

use App\Http\Controllers\Controller;
use App\Models\Appointment;
use App\Models\User;
use App\UseCases\Shared\ApiQuery;
use DateTimeImmutable;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Response;
use Illuminate\Support\Str;

class UnavailabilityController extends Controller
{
    private const array SORTABLE = [
        'id' => 'id',
        'book' => 'book_datetime',
        'start' => 'start_datetime',
        'end' => 'end_datetime',
        'location' => 'location',
        'notes' => 'notes',
        'providerId' => 'provider_id',
    ];

    public function index(Request $request): JsonResponse
    {
        $items = ApiQuery::apply(
            Appointment::query()->where('is_unavailability', true),
            $request,
            ['location', 'notes', 'start_datetime', 'end_datetime'],
            self::SORTABLE,
        );

        $payload = $items
            ->map(fn (Appointment $a) => ApiQuery::project($a->toUnavailabilityApiArray(), $request))
            ->values()
            ->all();

        return response()->json($payload);
    }

    public function show(Request $request, int $id): JsonResponse|Response
    {
        $item = Appointment::query()->where('is_unavailability', true)->find($id);
        if ($item === null) {
            return ApiQuery::notFound();
        }

        return response()->json(ApiQuery::project($item->toUnavailabilityApiArray(), $request));
    }

    public function store(Request $request): JsonResponse
    {
        $data = $request->json()->all();
        $mapped = [
            'book_datetime' => date('Y-m-d H:i:s'),
            'start_datetime' => $data['start'] ?? null,
            'end_datetime' => $data['end'] ?? null,
            'hash' => Str::random(12),
            'location' => $data['location'] ?? null,
            'notes' => $data['notes'] ?? null,
            'provider_id' => $data['providerId'] ?? null,
            'id_google_calendar' => $data['googleCalendarId'] ?? null,
            'id_caldav_calendar' => $data['caldavCalendarId'] ?? null,
            'is_unavailability' => true,
        ];

        if ($error = $this->validatePayload($mapped)) {
            return ApiQuery::error($error);
        }

        $item = Appointment::query()->create($mapped);

        return response()->json($item->toUnavailabilityApiArray(), 201);
    }

    public function update(Request $request, int $id): JsonResponse|Response
    {
        $item = Appointment::query()->where('is_unavailability', true)->find($id);
        if ($item === null) {
            return ApiQuery::notFound();
        }

        $data = $request->json()->all();
        $mapped = [
            'start_datetime' => array_key_exists('start', $data) ? $data['start'] : $item->start_datetime,
            'end_datetime' => array_key_exists('end', $data) ? $data['end'] : $item->end_datetime,
            'location' => array_key_exists('location', $data) ? $data['location'] : $item->location,
            'notes' => array_key_exists('notes', $data) ? $data['notes'] : $item->notes,
            'provider_id' => array_key_exists('providerId', $data) ? $data['providerId'] : $item->provider_id,
            'id_google_calendar' => array_key_exists('googleCalendarId', $data) ? $data['googleCalendarId'] : $item->id_google_calendar,
            'id_caldav_calendar' => array_key_exists('caldavCalendarId', $data) ? $data['caldavCalendarId'] : $item->id_caldav_calendar,
            'is_unavailability' => true,
        ];

        if ($error = $this->validatePayload($mapped)) {
            return ApiQuery::error($error);
        }

        $item->update($mapped);

        return response()->json($item->fresh()->toUnavailabilityApiArray());
    }

    public function destroy(int $id): JsonResponse|Response
    {
        $item = Appointment::query()->where('is_unavailability', true)->find($id);
        if ($item === null) {
            return ApiQuery::notFound();
        }

        $item->delete();

        return response('', 204);
    }

    /**
     * @param  array<string, mixed>  $payload
     */
    private function validatePayload(array $payload): ?string
    {
        $start = $payload['start_datetime'] ?? null;
        $end = $payload['end_datetime'] ?? null;
        $providerId = $payload['provider_id'] ?? null;

        if (! is_string($start) || $start === '' || ! is_string($end) || $end === '' || empty($providerId)) {
            return 'Not all required fields are provided.';
        }

        $sDt = DateTimeImmutable::createFromFormat('Y-m-d H:i:s', $start);
        $eDt = DateTimeImmutable::createFromFormat('Y-m-d H:i:s', $end);
        if (! $sDt || $sDt->format('Y-m-d H:i:s') !== $start) {
            return 'The unavailability start date time is invalid.';
        }
        if (! $eDt || $eDt->format('Y-m-d H:i:s') !== $end) {
            return 'The unavailability end date time is invalid.';
        }

        if (($eDt->getTimestamp() - $sDt->getTimestamp()) / 60 < 5) {
            return 'The unavailability duration cannot be less than 5 minutes.';
        }

        if (! User::query()->where('role', 'provider')->where('id', $providerId)->exists()) {
            return 'The unavailability provider ID was not found in the database: ' . $providerId;
        }

        return null;
    }
}
