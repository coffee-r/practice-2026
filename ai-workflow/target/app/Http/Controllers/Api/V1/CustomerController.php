<?php

namespace App\Http\Controllers\Api\V1;

use App\Http\Controllers\Controller;
use App\Models\User;
use App\UseCases\Shared\ApiQuery;
use App\UseCases\Shared\UserAccountService;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Response;
use Illuminate\Support\Facades\Hash;

class CustomerController extends Controller
{
    public function __construct(private readonly UserAccountService $accounts) {}

    public function index(Request $request): JsonResponse
    {
        $items = ApiQuery::apply(
            User::query()->where('role', 'customer'),
            $request,
            $this->accounts->searchableColumns(false),
            UserAccountService::SORTABLE,
        );

        $payload = $items
            ->map(fn (User $u) => ApiQuery::project($this->accounts->encodeCustomer($u), $request))
            ->values()
            ->all();

        return response()->json($payload);
    }

    public function show(Request $request, int $id): JsonResponse|Response
    {
        $user = User::query()->where('role', 'customer')->find($id);
        if ($user === null) {
            return ApiQuery::notFound();
        }

        return response()->json(ApiQuery::project($this->accounts->encodeCustomer($user), $request));
    }

    public function store(Request $request): JsonResponse
    {
        $fields = $this->accounts->decodeUserFields($request->json()->all(), [
            'timezone' => 'UTC',
            'language' => 'english',
            'role' => 'customer',
            'password' => Hash::make('customer-unused'),
        ]);
        $fields['role'] = 'customer';

        if ($error = $this->accounts->validateCustomer($fields)) {
            return ApiQuery::error($error);
        }

        $user = User::query()->create($fields);

        return response()->json($this->accounts->encodeCustomer($user), 201);
    }

    public function update(Request $request, int $id): JsonResponse|Response
    {
        $user = User::query()->where('role', 'customer')->find($id);
        if ($user === null) {
            return ApiQuery::notFound();
        }

        $fields = $this->accounts->decodeUserFields($request->json()->all(), $this->accounts->userDefaultsFromModel($user));

        if ($error = $this->accounts->validateCustomer($fields, $id)) {
            return ApiQuery::error($error);
        }

        $user->update($fields);

        return response()->json($this->accounts->encodeCustomer($user->fresh()));
    }

    public function destroy(int $id): JsonResponse|Response
    {
        $user = User::query()->where('role', 'customer')->find($id);
        if ($user === null) {
            return ApiQuery::notFound();
        }

        $user->delete();

        return response('', 204);
    }
}
