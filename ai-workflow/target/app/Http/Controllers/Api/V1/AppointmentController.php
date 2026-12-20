<?php

namespace App\Http\Controllers\Api\V1;

use App\Http\Controllers\Controller;
use App\Models\Appointment;
use App\Models\Service;
use App\Models\Setting;
use App\Models\User;
use App\UseCases\Shared\ApiQuery;
use App\UseCases\Shared\UserAccountService;
use DateInterval;
use DateTimeImmutable;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Response;
use Illuminate\Support\Str;

class AppointmentController extends Controller
{
    private const array SORTABLE = [
        'id' => 'id',
        'book' => 'book_datetime',
        'start' => 'start_datetime',
        'end' => 'end_datetime',
        'location' => 'location',
        'status' => 'status',
        'notes' => 'notes',
        'serviceId' => 'service_id',
        'providerId' => 'provider_id',
        'customerId' => 'customer_id',
    ];

    public function __construct(private readonly UserAccountService $accounts) {}

    public function index(Request $request): JsonResponse
    {
        $query = Appointment::query()->where('is_unavailability', false);

        if ($request->query->has('aggregates')) {
            $query->with(['service', 'provider.userSettings', 'provider.services', 'customer']);
        }

        if ($date = $request->query('date')) {
            $query->whereRaw('DATE(start_datetime) = ?', [(new DateTimeImmutable((string) $date))->format('Y-m-d')]);
        }
        if ($from = $request->query('from')) {
            $query->whereRaw('DATE(start_datetime) >= ?', [(new DateTimeImmutable((string) $from))->format('Y-m-d')]);
        }
        if ($till = $request->query('till')) {
            $query->whereRaw('DATE(end_datetime) <= ?', [(new DateTimeImmutable((string) $till))->format('Y-m-d')]);
        }
        if ($serviceId = $request->query('serviceId')) {
            $query->where('service_id', (int) $serviceId);
        }
        if ($providerId = $request->query('providerId')) {
            $query->where('provider_id', (int) $providerId);
        }
        if ($customerId = $request->query('customerId')) {
            $query->where('customer_id', (int) $customerId);
        }

        $items = ApiQuery::apply(
            $query,
            $request,
            ['location', 'notes', 'status', 'start_datetime', 'end_datetime'],
            self::SORTABLE,
        );

        $withAggregates = $request->query->has('aggregates');

        $payload = $items
            ->map(function (Appointment $a) use ($request, $withAggregates): array {
                $row = $a->toAppointmentApiArray();
                if ($withAggregates) {
                    $row['service'] = $a->service?->toApiArray();
                    $row['provider'] = $a->provider !== null ? $this->accounts->encodeProvider($a->provider) : null;
                    $row['customer'] = $a->customer !== null ? $this->accounts->encodeCustomer($a->customer) : null;
                }

                return ApiQuery::project($row, $request);
            })
            ->values()
            ->all();

        return response()->json($payload);
    }

    public function show(Request $request, int $id): JsonResponse|Response
    {
        $item = Appointment::query()->where('is_unavailability', false)->find($id);
        if ($item === null) {
            return ApiQuery::notFound();
        }

        return response()->json(ApiQuery::project($item->toAppointmentApiArray(), $request));
    }

    public function store(Request $request): JsonResponse
    {
        $data = $request->json()->all();
        $end = $data['end'] ?? null;
        if ($end === null && ! empty($data['start']) && ! empty($data['serviceId'])) {
            $svc = Service::query()->find((int) $data['serviceId']);
            if ($svc !== null) {
                $startDt = DateTimeImmutable::createFromFormat('Y-m-d H:i:s', (string) $data['start']);
                if ($startDt !== false) {
                    $end = $startDt->add(new DateInterval('PT' . (int) $svc->duration . 'M'))->format('Y-m-d H:i:s');
                }
            }
        }

        $mapped = [
            'book_datetime' => date('Y-m-d H:i:s'),
            'start_datetime' => $data['start'] ?? null,
            'end_datetime' => $end,
            'hash' => Str::random(12),
            'color' => $data['color'] ?? '#7cbae8',
            'status' => $data['status'] ?? '',
            'location' => $data['location'] ?? null,
            'notes' => $data['notes'] ?? null,
            'customer_id' => $data['customerId'] ?? null,
            'provider_id' => $data['providerId'] ?? null,
            'service_id' => $data['serviceId'] ?? null,
            'meeting_link' => $data['meetingLink'] ?? null,
            'id_google_calendar' => $data['googleCalendarId'] ?? null,
            'id_caldav_calendar' => $data['caldavCalendarId'] ?? null,
            'is_unavailability' => false,
        ];

        if ($error = $this->validatePayload($mapped)) {
            return ApiQuery::error($error);
        }

        $item = Appointment::query()->create($mapped);

        return response()->json($item->toAppointmentApiArray(), 201);
    }

    public function update(Request $request, int $id): JsonResponse|Response
    {
        $item = Appointment::query()->where('is_unavailability', false)->find($id);
        if ($item === null) {
            return ApiQuery::notFound();
        }

        $data = $request->json()->all();
        $mapped = [
            'start_datetime' => array_key_exists('start', $data) ? $data['start'] : $item->start_datetime,
            'end_datetime' => array_key_exists('end', $data) ? $data['end'] : $item->end_datetime,
            'color' => array_key_exists('color', $data) ? $data['color'] : $item->color,
            // legacy の api_decode は hash も読む（S20、S21 の採取はこれで予約のハッシュを決める）
            'hash' => array_key_exists('hash', $data) ? $data['hash'] : $item->hash,
            'status' => array_key_exists('status', $data) ? $data['status'] : $item->status,
            'location' => array_key_exists('location', $data) ? $data['location'] : $item->location,
            'notes' => array_key_exists('notes', $data) ? $data['notes'] : $item->notes,
            'customer_id' => array_key_exists('customerId', $data) ? $data['customerId'] : $item->customer_id,
            'provider_id' => array_key_exists('providerId', $data) ? $data['providerId'] : $item->provider_id,
            'service_id' => array_key_exists('serviceId', $data) ? $data['serviceId'] : $item->service_id,
            'meeting_link' => array_key_exists('meetingLink', $data) ? $data['meetingLink'] : $item->meeting_link,
            'id_google_calendar' => array_key_exists('googleCalendarId', $data) ? $data['googleCalendarId'] : $item->id_google_calendar,
            'id_caldav_calendar' => array_key_exists('caldavCalendarId', $data) ? $data['caldavCalendarId'] : $item->id_caldav_calendar,
            'is_unavailability' => false,
        ];

        if ($error = $this->validatePayload($mapped)) {
            return ApiQuery::error($error);
        }

        $item->update($mapped);

        return response()->json($item->fresh()->toAppointmentApiArray());
    }

    public function destroy(int $id): JsonResponse|Response
    {
        $item = Appointment::query()->where('is_unavailability', false)->find($id);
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
        $customerId = $payload['customer_id'] ?? null;
        $serviceId = $payload['service_id'] ?? null;

        $requireNotes = filter_var(Setting::query()->where('name', 'require_notes')->value('value'), FILTER_VALIDATE_BOOLEAN);

        if (
            ! is_string($start) || $start === '' ||
            ! is_string($end) || $end === '' ||
            empty($providerId) || empty($customerId) || empty($serviceId) ||
            ($requireNotes && empty($payload['notes']))
        ) {
            return 'Not all required fields are provided.';
        }

        $sDt = DateTimeImmutable::createFromFormat('Y-m-d H:i:s', $start);
        $eDt = DateTimeImmutable::createFromFormat('Y-m-d H:i:s', $end);
        if (! $sDt || $sDt->format('Y-m-d H:i:s') !== $start) {
            return 'The appointment start date time is invalid.';
        }
        if (! $eDt || $eDt->format('Y-m-d H:i:s') !== $end) {
            return 'The appointment end date time is invalid.';
        }

        $meetingLink = $payload['meeting_link'] ?? null;
        if (is_string($meetingLink) && $meetingLink !== '' && ! preg_match('#^https?://#i', $meetingLink)) {
            return 'URL scheme not allowed.';
        }

        $color = $payload['color'] ?? null;
        if (is_string($color) && $color !== '' && preg_match('/^#[0-9a-fA-F]{6}$/', $color) !== 1) {
            return 'The provided appointment color is invalid: ' . $color;
        }

        if (($eDt->getTimestamp() - $sDt->getTimestamp()) / 60 < 5) {
            return 'The appointment duration cannot be less than 5 minutes.';
        }

        if (! User::query()->where('role', 'provider')->where('id', $providerId)->exists()) {
            return 'The appointment provider ID was not found in the database: ' . $providerId;
        }

        if (! User::query()->where('role', 'customer')->where('id', $customerId)->exists()) {
            return 'The appointment customer ID was not found in the database: ' . $customerId;
        }

        if (! Service::query()->where('id', $serviceId)->exists()) {
            return 'Appointment service id is invalid.';
        }

        return null;
    }
}
