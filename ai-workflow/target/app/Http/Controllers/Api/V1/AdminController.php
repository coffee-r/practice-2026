<?php

namespace App\Http\Controllers\Api\V1;

use App\Http\Controllers\Controller;
use App\Models\User;
use App\UseCases\Shared\ApiQuery;
use App\UseCases\Shared\UserAccountService;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Response;

class AdminController extends Controller
{
    public function __construct(private readonly UserAccountService $accounts) {}

    public function index(Request $request): JsonResponse
    {
        $items = ApiQuery::apply(
            User::query()->with('userSettings')->where('role', 'admin'),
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
        $user = User::query()->with('userSettings')->where('role', 'admin')->find($id);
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
            'role' => 'admin',
            'password' => 'placeholder',
        ]);
        $fields['role'] = 'admin';
        $settings = $this->accounts->decodeSettings($data, [
            'notifications' => true,
            'calendar_view' => 'default',
        ]);

        if ($error = $this->accounts->validateStaff($fields, $settings, 'admin')) {
            return ApiQuery::error($error);
        }

        $user = User::query()->create($fields);
        $this->accounts->persistSettings($user, $settings);

        return response()->json($this->encode($user->fresh('userSettings')), 201);
    }

    public function update(Request $request, int $id): JsonResponse|Response
    {
        $user = User::query()->with('userSettings')->where('role', 'admin')->find($id);
        if ($user === null) {
            return ApiQuery::notFound();
        }

        $data = $request->json()->all();
        $fields = $this->accounts->decodeUserFields($data, $this->accounts->userDefaultsFromModel($user));
        $settings = $this->accounts->decodeSettings($data, $this->accounts->staffSettingsDefaults($user->userSettings));

        if ($error = $this->accounts->validateStaff($fields, $settings, 'admin', $id)) {
            return ApiQuery::error($error);
        }

        $user->update($fields);
        $this->accounts->persistSettings($user, $settings);

        return response()->json($this->encode($user->fresh('userSettings')));
    }

    public function destroy(int $id): JsonResponse|Response
    {
        $user = User::query()->where('role', 'admin')->find($id);
        if ($user === null) {
            return ApiQuery::notFound();
        }

        if (User::query()->where('role', 'admin')->count() <= 1) {
            return ApiQuery::error('Record could not be deleted as the app requires at least one admin user.', 500);
        }

        $user->delete();

        return response('', 204);
    }

    /**
     * @return array<string, mixed>
     */
    private function encode(User $user): array
    {
        $encoded = $this->accounts->encodeStaffBase($user);
        if ($user->userSettings !== null) {
            $encoded['settings'] = $this->accounts->encodeStaffSettings($user->userSettings);
        }

        return $encoded;
    }
}
