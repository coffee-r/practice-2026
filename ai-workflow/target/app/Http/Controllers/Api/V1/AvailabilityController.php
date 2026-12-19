<?php

namespace App\Http\Controllers\Api\V1;

use App\Http\Controllers\Controller;
use App\Models\Service;
use App\Models\User;
use App\Services\AvailabilityService;
use App\UseCases\Shared\ApiQuery;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;

class AvailabilityController extends Controller
{
    public function __construct(private readonly AvailabilityService $availability) {}

    public function get(Request $request): JsonResponse
    {
        $providerId = $request->query('providerId');
        $serviceId = $request->query('serviceId');
        $date = (string) ($request->query('date') ?: date('Y-m-d'));

        $provider = User::query()->with('userSettings')->where('role', 'provider')->find($providerId);
        if ($provider === null) {
            return ApiQuery::error('The provided provider ID was not found in the database: ' . $providerId);
        }

        $service = Service::query()->find($serviceId);
        if ($service === null) {
            return ApiQuery::error('The provided service ID was not found in the database: ' . $serviceId);
        }

        return response()->json($this->availability->getAvailableHours($date, $service, $provider));
    }
}
