<?php

namespace App\Http\Controllers\Api\V1;

use App\Http\Controllers\Controller;
use App\Models\Setting;
use App\UseCases\Shared\ApiQuery;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;

class SettingController extends Controller
{
    private const array PROTECTED_SETTINGS = [
        'api_token',
        'google_client_secret',
        'ldap_password',
        'altcha_hmac_key',
    ];

    private const array SORTABLE = [
        'name' => 'name',
        'value' => 'value',
    ];

    public function index(Request $request): JsonResponse
    {
        $query = Setting::query()->whereNotIn('name', self::PROTECTED_SETTINGS);

        $items = ApiQuery::apply($query, $request, ['name', 'value'], self::SORTABLE);

        $payload = $items
            ->map(fn (Setting $setting) => ApiQuery::project($setting->toApiArray(), $request))
            ->values()
            ->all();

        return response()->json($payload);
    }

    public function show(string $name): JsonResponse
    {
        if (! preg_match('/^[a-z0-9_]+$/', $name)) {
            return ApiQuery::error('The setting name may only contain lowercase letters, digits and underscores.');
        }

        if (in_array($name, self::PROTECTED_SETTINGS, true)) {
            return ApiQuery::error('This setting cannot be read through the API.', 403);
        }

        $value = Setting::query()->where('name', $name)->value('value');

        return response()->json([
            'name' => $name,
            'value' => $value,
        ]);
    }

    public function update(Request $request, string $name): JsonResponse
    {
        if (! preg_match('/^[a-z0-9_]+$/', $name)) {
            return ApiQuery::error('The setting name may only contain lowercase letters, digits and underscores.');
        }

        if (in_array($name, self::PROTECTED_SETTINGS, true)) {
            return ApiQuery::error('This setting cannot be changed through the API.', 403);
        }

        $value = $request->input('value');

        Setting::query()->updateOrCreate(
            ['name' => $name],
            ['value' => $value !== null ? (string) $value : null],
        );

        return response()->json([
            'name' => $name,
            'value' => $value,
        ]);
    }
}
