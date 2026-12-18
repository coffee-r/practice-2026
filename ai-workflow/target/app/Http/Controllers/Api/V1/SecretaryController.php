<?php

namespace App\Http\Controllers\Api\V1;

use App\Http\Controllers\Controller;
use App\Models\User;
use App\Services\UserAccountService;
use App\Support\ApiQuery;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Response;

class SecretaryController extends Controller
{
    public function __construct(private readonly UserAccountService $accounts) {}

    public function index(Request $request): JsonResponse
    {
        $items = ApiQuery::apply(
            User::query()->with(['userSettings', 'managedProviders'])->where('role', 'secretary'),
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
        $user = User::query()->with(['userSettings', 'managedProviders'])->where('role', 'secretary')->find($id);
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
            'role' => 'secretary',
            'password' => 'placeholder',
        ]);
        $fields['role'] = 'secretary';
        $settings = $this->accounts->decodeSettings($data, [
            'notifications' => true,
            'calendar_view' => 'default',
        ]);

        if ($error = $this->accounts->validateStaff($fields, $settings, 'secretary')) {
            return ApiQuery::error($error);
        }

        $providers = $data['providers'] ?? [];
        if ($error = $this->validateProviders($providers)) {
            return ApiQuery::error($error);
        }

        $user = User::query()->create($fields);
        $this->accounts->persistSettings($user, $settings);
        $user->managedProviders()->sync(array_values(array_unique(array_map('intval', $providers))));

        return response()->json($this->encode($user->fresh(['userSettings', 'managedProviders'])), 201);
    }

    public function update(Request $request, int $id): JsonResponse|Response
    {
        $user = User::query()->with(['userSettings', 'managedProviders'])->where('role', 'secretary')->find($id);
        if ($user === null) {
            return ApiQuery::notFound();
        }

        $data = $request->json()->all();
        $fields = $this->accounts->decodeUserFields($data, $this->accounts->userDefaultsFromModel($user));
        $settings = $this->accounts->decodeSettings($data, $this->accounts->staffSettingsDefaults($user->userSettings));

        if ($error = $this->accounts->validateStaff($fields, $settings, 'secretary', $id)) {
            return ApiQuery::error($error);
        }

        $providers = array_key_exists('providers', $data) ? $data['providers'] : null;
        if ($providers !== null && ($error = $this->validateProviders($providers))) {
            return ApiQuery::error($error);
        }

        $user->update($fields);
        $this->accounts->persistSettings($user, $settings);
        if ($providers !== null) {
            $user->managedProviders()->sync(array_values(array_unique(array_map('intval', $providers))));
        }

        return response()->json($this->encode($user->fresh(['userSettings', 'managedProviders'])));
    }

    public function destroy(int $id): JsonResponse|Response
    {
        $user = User::query()->where('role', 'secretary')->find($id);
        if ($user === null) {
            return ApiQuery::notFound();
        }

        $user->delete();

        return response('', 204);
    }

    private function validateProviders(mixed $providers): ?string
    {
        if (! is_array($providers)) {
            return 'The provided secretary providers are invalid.';
        }

        if ($providers === []) {
            return null;
        }

        foreach ($providers as $pid) {
            if (! is_numeric($pid)) {
                return 'The provided secretary providers are invalid.';
            }
        }

        $ids = array_values(array_unique(array_map('intval', $providers)));
        $count = User::query()->where('role', 'provider')->whereIn('id', $ids)->count();
        if ($count !== count($ids)) {
            return 'The provided secretary providers were not found in the database.';
        }

        return null;
    }

    /**
     * @return array<string, mixed>
     */
    private function encode(User $user): array
    {
        $encoded = $this->accounts->encodeStaffBase($user);
        $encoded['providers'] = $user->managedProviders->pluck('id')->map(fn ($v) => (int) $v)->values()->all();
        if ($user->userSettings !== null) {
            $encoded['settings'] = $this->accounts->encodeStaffSettings($user->userSettings);
        }

        return $encoded;
    }
}
