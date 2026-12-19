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

    public function show(Request $request, int $id): JsonResponse|Response
    {
        $category = ServiceCategory::query()->find($id);
        if ($category === null) {
            return ApiQuery::notFound();
        }

        return response()->json(ApiQuery::project($category->toApiArray(), $request));
    }

    public function store(Request $request): JsonResponse
    {
        $data = $this->rawJsonPayload($request);
        $name = $data['name'] ?? null;

        // 現行 Service_categories_model::validate は empty($name) のため空白のみを通す（DIV-S01-01 で人間の判断待ち）。
        if (! is_string($name) || $name === '') {
            return ApiQuery::error('Not all required fields are provided: name is required.');
        }

        $category = ServiceCategory::query()->create([
            'name' => $name,
            'description' => $data['description'] ?? null,
        ]);

        return response()->json($category->toApiArray(), 201);
    }

    public function update(Request $request, int $id): JsonResponse|Response
    {
        $category = ServiceCategory::query()->find($id);
        if ($category === null) {
            return ApiQuery::notFound();
        }

        $data = $this->rawJsonPayload($request);
        $name = array_key_exists('name', $data) ? $data['name'] : $category->name;

        // 現行 Service_categories_model::validate は empty($name) のため空白のみを通す（DIV-S01-01 で人間の判断待ち）。
        if (! is_string($name) || $name === '') {
            return ApiQuery::error('Not all required fields are provided: name is required.');
        }

        $category->update([
            'name' => $name,
            'description' => array_key_exists('description', $data) ? $data['description'] : $category->description,
        ]);

        return response()->json($category->fresh()->toApiArray());
    }

    /**
     * 空白のみの name を TrimStrings / ConvertEmptyStringsToNull が潰さないよう生の JSON を読む（DIV-S01-01 判断待ち）。
     *
     * @return array<string, mixed>
     */
    private function rawJsonPayload(Request $request): array
    {
        $decoded = json_decode($request->getContent(), true);

        return is_array($decoded) ? $decoded : [];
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
}
