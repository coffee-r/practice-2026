<?php

namespace App\Http\Controllers;

use App\Models\ServiceCategory;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use InvalidArgumentException;

/**
 * 管理画面のサービスカテゴリの AJAX（legacy の Service_categories の search/store/find/update/destroy）。
 *
 * ログインのセッションと権限は routes/web.php の can:manage-services で見る。未ログインは 403（DIV-S16-01）。
 * POST だけのルートに GET が来たら Laravel のルーティングが 405 を返す（DIV-S16-02、POL-001）。
 * CSRF は Laravel の web ミドルウェアで見る（DIV-S16-03、不一致は 419）。
 * エラーは bootstrap/app.php で {success: false, message} の JSON にする（POL-002）。
 * 入力の誤りは InvalidArgumentException（400）、legacy の json_exception と同じ。
 */
class ServiceCategoryController extends Controller
{
    /** legacy の allowed_service_category_fields */
    private const array ALLOWED_FIELDS = ['id', 'name', 'description'];

    /** legacy の列名から target の列名へ（order_by で使える列） */
    private const array SORTABLE = [
        'id' => 'id',
        'name' => 'name',
        'description' => 'description',
        'create_datetime' => 'created_at',
        'update_datetime' => 'updated_at',
    ];

    public function search(Request $request): JsonResponse
    {
        $keyword = $this->optionalString($request, 'keyword') ?? '';
        $orderBy = $this->optionalString($request, 'order_by') ?? 'update_datetime DESC';
        $this->assertOptionalNumeric($request, 'limit');
        $this->assertOptionalNumeric($request, 'offset');
        $limit = max(1, $request->filled('limit') ? $request->integer('limit') : 1000);
        // 負の offset は Builder::offset が 0 にする（legacy の max(0, …) と同じ）。
        $offset = $request->integer('offset');

        // legacy の MySQL の LIKE は大文字小文字を区別しないので ilike。
        $query = ServiceCategory::query()
            ->where(fn ($q) => $q->where('name', 'ilike', "%{$keyword}%")
                ->orWhere('description', 'ilike', "%{$keyword}%"));

        foreach ($this->orderBy($orderBy) as [$column, $direction]) {
            $query->orderBy($column, $direction);
        }

        $rows = $query->limit($limit)->offset($offset)->get()
            ->map(fn (ServiceCategory $category) => $this->toLegacyArray($category))
            ->values()
            ->all();

        return response()->json($rows);
    }

    public function store(Request $request): JsonResponse
    {
        $id = $this->save($request);

        return response()->json(['success' => true, 'id' => $id]);
    }

    public function find(Request $request): JsonResponse
    {
        $category = $this->findOrFail($this->categoryId($request));

        return response()->json($this->toLegacyArray($category));
    }

    public function update(Request $request): JsonResponse
    {
        $id = $this->save($request);

        return response()->json(['success' => true, 'id' => $id]);
    }

    public function destroy(Request $request): JsonResponse
    {
        $category = $this->findOrFail($this->categoryId($request));

        $category->delete();

        return response()->json(['success' => true]);
    }

    /**
     * legacy の store と update は同じ処理（id があれば更新、なければ追加）。
     */
    private function save(Request $request): int
    {
        $input = $request->input('service_category');

        if (! is_array($input)) {
            throw new InvalidArgumentException("Request parameter 'service_category' must be of type array.");
        }

        $data = array_intersect_key($input, array_flip(self::ALLOWED_FIELDS));

        $id = $data['id'] ?? null;
        $existing = null;

        if (! empty($id)) {
            $existing = ServiceCategory::query()->find($id);

            if ($existing === null) {
                throw new InvalidArgumentException(
                    'The provided service-category ID does not exist in the database: '.$id,
                );
            }
        }

        if (empty($data['name'])) {
            throw new InvalidArgumentException('Not all required fields are provided: '.print_r($data, true));
        }

        // id は ServiceCategory の fillable にないので、fill と create では入らない。
        if ($existing !== null) {
            $existing->fill($data)->save();

            return $existing->id;
        }

        return ServiceCategory::query()->create($data)->id;
    }

    private function categoryId(Request $request): int
    {
        $value = $request->input('service_category_id');

        if (! is_numeric($value)) {
            throw new InvalidArgumentException("Request parameter 'service_category_id' must be of type numeric.");
        }

        $id = filter_var($value, FILTER_VALIDATE_INT);

        if ($id === false || $id <= 0) {
            throw new InvalidArgumentException('Invalid service category ID provided.');
        }

        return $id;
    }

    private function findOrFail(int $id): ServiceCategory
    {
        $category = ServiceCategory::query()->find($id);

        if ($category === null) {
            throw new InvalidArgumentException(
                'The provided service-category ID was not found in the database: '.$id,
            );
        }

        return $category;
    }

    private function optionalString(Request $request, string $key): ?string
    {
        $value = $request->input($key);

        if ($value !== null && ! is_string($value)) {
            throw new InvalidArgumentException("Request parameter '{$key}' must be of type string.");
        }

        return $value;
    }

    private function assertOptionalNumeric(Request $request, string $key): void
    {
        $value = $request->input($key);

        if ($value !== null && ! is_numeric($value)) {
            throw new InvalidArgumentException("Request parameter '{$key}' must be of type numeric.");
        }
    }

    /**
     * legacy の quote_order_by と同じく「列 [ASC|DESC], ...」を読み、知らない列は飛ばす。
     *
     * @return list<array{0: string, 1: string}>
     */
    private function orderBy(string $orderBy): array
    {
        $out = [];

        foreach (explode(',', $orderBy) as $part) {
            $tokens = preg_split('/\s+/', trim($part)) ?: [];
            $column = self::SORTABLE[$tokens[0] ?? ''] ?? null;

            if ($column === null) {
                continue;
            }

            $direction = strtoupper($tokens[1] ?? '') === 'DESC' ? 'desc' : 'asc';
            $out[] = [$column, $direction];
        }

        return $out;
    }

    /**
     * @return array{id: int, name: string, description: ?string, create_datetime: string, update_datetime: string}
     */
    private function toLegacyArray(ServiceCategory $category): array
    {
        return [
            'id' => $category->id,
            'name' => $category->name,
            'description' => $category->description,
            'create_datetime' => $category->created_at->format('Y-m-d H:i:s'),
            'update_datetime' => $category->updated_at->format('Y-m-d H:i:s'),
        ];
    }
}
