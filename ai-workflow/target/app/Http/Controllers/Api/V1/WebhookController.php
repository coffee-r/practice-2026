<?php

namespace App\Http\Controllers\Api\V1;

use App\Http\Controllers\Controller;
use App\Models\Webhook;
use App\UseCases\Shared\ApiQuery;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Response;

class WebhookController extends Controller
{
    private const array SORTABLE = [
        'id' => 'id',
        'name' => 'name',
        'url' => 'url',
        'actions' => 'actions',
        'action' => 'actions',
        'secretHeader' => 'secret_header',
        'secretToken' => 'secret_token',
        'isSslVerified' => 'is_ssl_verified',
        'notes' => 'notes',
    ];

    public function index(Request $request): JsonResponse
    {
        $items = ApiQuery::apply(
            Webhook::query(),
            $request,
            ['name', 'url', 'actions'],
            self::SORTABLE,
        );

        $payload = $items
            ->map(fn (Webhook $wh) => ApiQuery::project($wh->toApiArray(), $request))
            ->values()
            ->all();

        return response()->json($payload);
    }

    public function show(Request $request, int $id): JsonResponse|Response
    {
        $wh = Webhook::query()->find($id);
        if ($wh === null) {
            return ApiQuery::notFound();
        }

        return response()->json(ApiQuery::project($wh->toApiArray(), $request));
    }

    public function store(Request $request): JsonResponse
    {
        $data = $request->json()->all();
        $mapped = [
            'name' => $data['name'] ?? null,
            'url' => $data['url'] ?? null,
            'actions' => $data['actions'] ?? null,
            'secret_header' => array_key_exists('secretHeader', $data) ? $data['secretHeader'] : 'X-Ea-Token',
            'secret_token' => $data['secretToken'] ?? null,
            'is_ssl_verified' => array_key_exists('isSslVerified', $data) ? (bool) $data['isSslVerified'] : true,
            'notes' => $data['notes'] ?? null,
        ];

        if ($error = $this->validatePayload($mapped)) {
            return ApiQuery::error($error);
        }

        $wh = Webhook::query()->create($mapped);

        return response()->json($wh->toApiArray(), 201);
    }

    public function update(Request $request, int $id): JsonResponse|Response
    {
        $wh = Webhook::query()->find($id);
        if ($wh === null) {
            return ApiQuery::notFound();
        }

        $data = $request->json()->all();
        $mapped = [
            'name' => array_key_exists('name', $data) ? $data['name'] : $wh->name,
            'url' => array_key_exists('url', $data) ? $data['url'] : $wh->url,
            'actions' => array_key_exists('actions', $data) ? $data['actions'] : $wh->actions,
            'secret_header' => array_key_exists('secretHeader', $data) ? $data['secretHeader'] : $wh->secret_header,
            'secret_token' => array_key_exists('secretToken', $data) ? $data['secretToken'] : $wh->secret_token,
            'is_ssl_verified' => array_key_exists('isSslVerified', $data) ? (bool) $data['isSslVerified'] : $wh->is_ssl_verified,
            'notes' => array_key_exists('notes', $data) ? $data['notes'] : $wh->notes,
        ];

        if ($error = $this->validatePayload($mapped)) {
            return ApiQuery::error($error);
        }

        $wh->update($mapped);

        return response()->json($wh->fresh()->toApiArray());
    }

    public function destroy(int $id): JsonResponse|Response
    {
        $wh = Webhook::query()->find($id);
        if ($wh === null) {
            return ApiQuery::notFound();
        }

        $wh->delete();

        return response('', 204);
    }

    /**
     * @param  array<string, mixed>  $payload
     */
    private function validatePayload(array $payload): ?string
    {
        $name = $payload['name'] ?? null;
        $url = $payload['url'] ?? null;

        if (! is_string($name) || trim($name) === '' || ! is_string($url) || trim($url) === '') {
            return 'Not all required fields are provided.';
        }

        if (! filter_var($url, FILTER_VALIDATE_URL)) {
            return 'The provided URL is invalid: ' . $url;
        }

        if (! preg_match('#^https?://#i', $url)) {
            return 'URL scheme not allowed.';
        }

        $header = $payload['secret_header'] ?? null;
        if (is_string($header) && $header !== '' && preg_match('/^[!#$%&\'*+.^_`|~0-9A-Za-z-]+$/', $header) !== 1) {
            return 'The provided secret header is not a valid HTTP header name.';
        }

        return null;
    }
}
