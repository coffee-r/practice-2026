<?php

namespace App\Http\Controllers\Api\V1;

use App\Http\Controllers\Controller;
use App\Models\Service;
use App\Models\Setting;
use App\Models\User;
use App\Services\UserAccountService;
use App\Support\ApiQuery;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Response;

class ProviderController extends Controller
{
    public function __construct(private readonly UserAccountService $accounts) {}

    public function index(Request $request): JsonResponse
    {
        $items = ApiQuery::apply(
            User::query()->with(['userSettings', 'services'])->where('role', 'provider'),
            $request,
            $this->accounts->searchableColumns(),
            UserAccountService::SORTABLE,
        );

        $payload = $items
            ->map(fn (User $u) => ApiQuery::project($this->encode($u), $request))
            ->values()
            ->all();

        return response()->json($payload);
    }

    public function show(Request $request, int $id): JsonResponse|Response
    {
        $user = User::query()->with(['userSettings', 'services'])->where('role', 'provider')->find($id);
        if ($user === null) {
            return ApiQuery::notFound();
        }

        return response()->json(ApiQuery::project($this->encode($user), $request));
    }

    public function store(Request $request): JsonResponse
    {
        $data = $request->json()->all();
        $fields = $this->accounts->decodeUserFields($data, [
            'timezone' => 'UTC',
            'language' => 'english',
            'is_private' => false,
            'role' => 'provider',
            'password' => 'placeholder',
        ]);
        $fields['role'] = 'provider';

        $defaultPlan = Setting::query()->where('name', 'company_working_plan')->value('value');
        $settings = $this->accounts->decodeSettings($data, [
            'notifications' => true,
            'calendar_view' => 'default',
            'google_sync' => false,
            'caldav_sync' => false,
            'sync_past_days' => 30,
            'sync_future_days' => 90,
            'working_plan' => $defaultPlan,
            'working_plan_exceptions' => '{}',
        ]);

        if ($error = $this->accounts->validateStaff($fields, $settings, 'provider')) {
            return ApiQuery::error($error);
        }

        $services = $data['services'] ?? [];
        if ($error = $this->validateServices($services)) {
            return ApiQuery::error($error);
        }

        $user = User::query()->create($fields);
        $this->accounts->persistSettings($user, $settings);
        $user->services()->sync(array_values(array_unique(array_map('intval', $services))));

        return response()->json($this->encode($user->fresh(['userSettings', 'services'])), 201);
    }

    public function update(Request $request, int $id): JsonResponse|Response
    {
        $user = User::query()->with(['userSettings', 'services'])->where('role', 'provider')->find($id);
        if ($user === null) {
            return ApiQuery::notFound();
        }

        $data = $request->json()->all();
        $fields = $this->accounts->decodeUserFields($data, $this->accounts->userDefaultsFromModel($user));
        $settings = $this->accounts->decodeSettings($data, $this->accounts->staffSettingsDefaults($user->userSettings, true));

        if ($error = $this->accounts->validateStaff($fields, $settings, 'provider', $id)) {
            return ApiQuery::error($error);
        }

        $services = array_key_exists('services', $data) ? $data['services'] : null;
        if ($services !== null && ($error = $this->validateServices($services))) {
            return ApiQuery::error($error);
        }

        $user->update($fields);
        $this->accounts->persistSettings($user, $settings);
        if ($services !== null) {
            $user->services()->sync(array_values(array_unique(array_map('intval', $services))));
        }

        return response()->json($this->encode($user->fresh(['userSettings', 'services'])));
    }

    public function destroy(int $id): JsonResponse|Response
    {
        $user = User::query()->where('role', 'provider')->find($id);
        if ($user === null) {
            return ApiQuery::notFound();
        }

        $user->delete();

        return response('', 204);
    }

    private function validateServices(mixed $services): ?string
    {
        if (! is_array($services)) {
            return 'The provided provider services are invalid.';
        }

        if ($services === []) {
            return null;
        }

        foreach ($services as $sid) {
            if (! is_numeric($sid)) {
                return 'The provided provider services are invalid.';
            }
        }

        $ids = array_values(array_unique(array_map('intval', $services)));
        $count = Service::query()->whereIn('id', $ids)->count();
        if ($count !== count($ids)) {
            return 'The provided provider services were not found in the database.';
        }

        return null;
    }

    /**
     * @return array<string, mixed>
     */
    private function encode(User $user): array
    {
        return $this->accounts->encodeProvider($user);
    }
}
