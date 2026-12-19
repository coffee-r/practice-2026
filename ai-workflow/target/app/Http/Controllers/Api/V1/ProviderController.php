<?php

namespace App\Http\Controllers\Api\V1;

use App\Http\Controllers\Controller;
use App\Models\Service;
use App\Models\Setting;
use App\Models\User;
use App\UseCases\Shared\ApiQuery;
use App\UseCases\Shared\UserAccountService;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Response;

class ProviderController extends Controller
{
    /** 一覧で N+1 を避けるための先読み。1件の取得は遅延読み込みで足りる。 */
    private const RELATIONS = ['userSettings', 'services'];

    /** 新規作成時の users の既定値（timezone と language は DB の既定と同じ）。 */
    private const STORE_USER_DEFAULTS = [
        'timezone' => 'UTC',
        'language' => 'english',
        'is_private' => false,
        'role' => 'provider',
        'password' => 'placeholder',
    ];

    public function __construct(private readonly UserAccountService $accounts) {}

    public function index(Request $request): JsonResponse
    {
        $items = ApiQuery::apply(
            User::query()->with(self::RELATIONS)->where('role', 'provider'),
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
        $user = $this->findProvider($id);
        if ($user === null) {
            return ApiQuery::notFound();
        }

        return response()->json(ApiQuery::project($this->encode($user), $request));
    }

    public function store(Request $request): JsonResponse
    {
        $data = $request->json()->all();
        $fields = $this->accounts->decodeUserFields($data, self::STORE_USER_DEFAULTS);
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
        $user->services()->sync($this->serviceIds($services));

        return response()->json($this->encode($user->fresh()), 201);
    }

    public function update(Request $request, int $id): JsonResponse|Response
    {
        $user = $this->findProvider($id);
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
            $user->services()->sync($this->serviceIds($services));
        }

        return response()->json($this->encode($user->fresh()));
    }

    public function destroy(int $id): JsonResponse|Response
    {
        $user = $this->findProvider($id);
        if ($user === null) {
            return ApiQuery::notFound();
        }

        $user->delete();

        return response('', 204);
    }

    private function findProvider(int $id): ?User
    {
        return User::query()->where('role', 'provider')->find($id);
    }

    private function validateServices(mixed $services): ?string
    {
        if (! is_array($services)) {
            return 'The provided provider services are invalid.';
        }

        foreach ($services as $sid) {
            if (! is_numeric($sid)) {
                return 'The provided provider services are invalid.';
            }
        }

        $ids = $this->serviceIds($services);
        $count = Service::query()->whereIn('id', $ids)->count();
        if ($count !== count($ids)) {
            return 'The provided provider services were not found in the database.';
        }

        return null;
    }

    /**
     * 重複を除いた整数の ID。キーは飛んでよい（sync も whereIn も値だけを見る）。
     *
     * @param  array<mixed>  $services
     * @return array<int, int>
     */
    private function serviceIds(array $services): array
    {
        return array_unique(array_map('intval', $services));
    }

    /**
     * @return array<string, mixed>
     */
    private function encode(User $user): array
    {
        return $this->accounts->encodeProvider($user);
    }
}
