<?php

namespace App\Http\Controllers\Api\V1;

use App\Http\Controllers\Controller;
use App\Models\ServiceCategory;
use App\UseCases\Shared\ApiQuery;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Response;

class ServiceCategoryController extends Controller
{
    private const int MAX_NAME_LENGTH = 255;

    private const array SORTABLE = [
        'id' => 'id',
        'name' => 'name',
        'description' => 'description',
    ];

    public function index(Request $request): JsonResponse
    {
        $items = ApiQuery::apply(
            ServiceCategory::query(),
            $request,
            ['name', 'description'],
            self::SORTABLE,
        );

        $payload = $items
            ->map(fn (ServiceCategory $cat) => ApiQuery::project($cat->toApiArray(), $request))
            ->values()
            ->all();

        return response()->json($payload);
    }

    public function show(Request $request, int $id): JsonResponse
    {
        $category = ServiceCategory::query()->find($id);
        if ($category === null) {
            return ApiQuery::notFound();
        }

        return response()->json(ApiQuery::project($category->toApiArray(), $request));
    }

    public function store(Request $request): JsonResponse
    {
        $data = $request->only(['name', 'description']);
        $name = $data['name'] ?? null;
        $description = $data['description'] ?? null;

        if ($error = $this->validatePayload($name, $description)) {
            return ApiQuery::error($error);
        }

        $category = ServiceCategory::query()->create([
            'name' => $name,
            'description' => $description,
        ]);

        return response()->json($category->toApiArray(), 201);
    }

    public function update(Request $request, int $id): JsonResponse
    {
        $category = ServiceCategory::query()->find($id);
        if ($category === null) {
            return ApiQuery::notFound();
        }

        $data = $request->only(['name', 'description']);
        $name = array_key_exists('name', $data) ? $data['name'] : $category->name;
        $description = array_key_exists('description', $data) ? $data['description'] : $category->description;

        if ($error = $this->validatePayload($name, $description)) {
            return ApiQuery::error($error);
        }

        $category->update([
            'name' => $name,
            'description' => $description,
        ]);

        return response()->json($category->toApiArray());
    }

    public function destroy(int $id): JsonResponse|Response
    {
        $category = ServiceCategory::query()->find($id);
        if ($category === null) {
            return ApiQuery::notFound();
        }

        $category->delete();

        return response('', 204);
    }

    private function validatePayload(mixed $name, mixed $description): ?string
    {
        if (! is_string($name) || trim($name) === '') {
            return 'Not all required fields are provided: name is required.';
        }

        if (mb_strlen($name, 'UTF-8') > self::MAX_NAME_LENGTH) {
            return 'Invalid field: name must be at most ' . self::MAX_NAME_LENGTH . ' characters.';
        }

        if ($description !== null && ! is_string($description)) {
            return 'Invalid field: description must be a string or null.';
        }

        return null;
    }
}
