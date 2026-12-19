<?php

namespace App\Http\Controllers\Api\V1;

use App\Http\Controllers\Controller;
use App\Models\Service;
use App\Models\ServiceCategory;
use App\UseCases\Shared\ApiQuery;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Response;

class ServiceController extends Controller
{
    private const int MINIMUM_DURATION = 5;

    private const array SORTABLE = [
        'id' => 'id',
        'name' => 'name',
        'duration' => 'duration',
        'price' => 'price',
        'currency' => 'currency',
        'description' => 'description',
        'location' => 'location',
        'slotInterval' => 'slot_interval',
        'attendantsNumber' => 'attendants_number',
        'isPrivate' => 'is_private',
        'serviceCategoryId' => 'service_category_id',
    ];

    public function index(Request $request): JsonResponse
    {
        $items = ApiQuery::apply(
            Service::query(),
            $request,
            ['name', 'description'],
            self::SORTABLE,
        );

        $payload = $items
            ->map(fn (Service $service) => ApiQuery::project($service->toApiArray(), $request))
            ->values()
            ->all();

        return response()->json($payload);
    }

    public function show(Request $request, int $id): JsonResponse|Response
    {
        $service = Service::query()->find($id);
        if ($service === null) {
            return ApiQuery::notFound();
        }

        return response()->json(ApiQuery::project($service->toApiArray(), $request));
    }

    public function store(Request $request): JsonResponse
    {
        $data = $request->json()->all();
        $mapped = $this->decodeInput($data, [
            'duration' => 30,
            'price' => 0,
            'currency' => null,
            'description' => null,
            'location' => null,
            'color' => '#7cbae8',
            'slot_interval' => 15,
            'attendants_number' => null,
            'is_private' => false,
            'service_category_id' => null,
        ]);

        if ($error = $this->validatePayload($mapped)) {
            return ApiQuery::error($error);
        }

        $service = Service::query()->create($mapped);

        return response()->json($service->toApiArray(), 201);
    }

    public function update(Request $request, int $id): JsonResponse|Response
    {
        $service = Service::query()->find($id);
        if ($service === null) {
            return ApiQuery::notFound();
        }

        $data = $request->json()->all();
        $mapped = $this->decodeInput($data, [
            'name' => $service->name,
            'duration' => $service->duration,
            'price' => $service->price,
            'currency' => $service->currency,
            'description' => $service->description,
            'location' => $service->location,
            'color' => $service->color,
            'slot_interval' => $service->slot_interval,
            'attendants_number' => $service->attendants_number,
            'is_private' => $service->is_private,
            'service_category_id' => $service->service_category_id,
        ]);

        if ($error = $this->validatePayload($mapped)) {
            return ApiQuery::error($error);
        }

        $service->update($mapped);

        return response()->json($service->fresh()->toApiArray());
    }

    public function destroy(int $id): JsonResponse|Response
    {
        $service = Service::query()->find($id);
        if ($service === null) {
            return ApiQuery::notFound();
        }

        $service->delete();

        return response('', 204);
    }

    /**
     * @param  array<string, mixed>  $data
     * @param  array<string, mixed>  $defaults
     * @return array<string, mixed>
     */
    private function decodeInput(array $data, array $defaults): array
    {
        $map = [
            'name' => 'name',
            'duration' => 'duration',
            'price' => 'price',
            'currency' => 'currency',
            'description' => 'description',
            'location' => 'location',
            'color' => 'color',
            'slotInterval' => 'slot_interval',
            'attendantsNumber' => 'attendants_number',
            'isPrivate' => 'is_private',
            'serviceCategoryId' => 'service_category_id',
        ];

        $result = $defaults;
        foreach ($map as $apiKey => $dbKey) {
            if (array_key_exists($apiKey, $data)) {
                $result[$dbKey] = $data[$apiKey];
            }
        }

        $result['is_private'] = (bool) ($result['is_private'] ?? false);

        return $result;
    }

    /**
     * @param  array<string, mixed>  $payload
     */
    private function validatePayload(array $payload): ?string
    {
        // 空白だけの名前は TrimStrings と ConvertEmptyStringsToNull で null になっている。
        if (! is_string($payload['name'] ?? null)) {
            return 'Not all required fields are provided: name is required.';
        }

        $categoryId = $payload['service_category_id'] ?? null;
        if ($categoryId !== null && ! ServiceCategory::query()->where('id', $categoryId)->exists()) {
            return 'The provided category ID was not found in the database: ' . $categoryId;
        }

        $color = $payload['color'] ?? null;
        if (is_string($color) && $color !== '' && preg_match('/^#[0-9a-fA-F]{6}$/', $color) !== 1) {
            return 'The provided service color is invalid: ' . $color;
        }

        // 現行 Services_model::validate は !empty($service['duration']) のため duration=0 を通す（DIV-S02-01 で人間の判断待ち）。
        if (! empty($payload['duration']) && (int) $payload['duration'] < self::MINIMUM_DURATION) {
            return 'The service duration cannot be less than ' . self::MINIMUM_DURATION . ' minutes long.';
        }

        if ((float) $payload['price'] < 0) {
            return 'The service price cannot be negative: ' . $payload['price'];
        }

        if ((int) $payload['slot_interval'] < 1) {
            return 'The service slot interval must be at least 1 minute.';
        }

        $attendants = $payload['attendants_number'] ?? null;
        if ($attendants === null || (int) $attendants < 1) {
            return 'The provided attendants number is invalid: ' . ($attendants ?? '');
        }

        return null;
    }
}
