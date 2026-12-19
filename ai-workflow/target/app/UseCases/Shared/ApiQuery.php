<?php

namespace App\UseCases\Shared;

use Illuminate\Database\Eloquent\Builder;
use Illuminate\Database\Eloquent\Collection;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Symfony\Component\HttpKernel\Exception\HttpException;

class ApiQuery
{
    /**
     * @template TModel of Model
     *
     * @param  Builder<TModel>  $query
     * @param  array<int, string>  $searchableColumns
     * @param  array<string, string>  $sortableFieldMap
     * @return Collection<int, TModel>
     */
    public static function apply(
        Builder $query,
        Request $request,
        array $searchableColumns,
        array $sortableFieldMap,
    ): Collection {
        $keyword = self::stringQuery($request, 'q');
        if ($keyword !== null && $keyword !== '') {
            $escaped = str_replace(['\\', '%', '_'], ['\\\\', '\\%', '\\_'], $keyword);
            $pattern = '%' . $escaped . '%';
            $query->where(function (Builder $sub) use ($searchableColumns, $pattern): void {
                foreach ($searchableColumns as $index => $column) {
                    if ($column === 'raw:full_name') {
                        $rawMethod = $index === 0 ? 'whereRaw' : 'orWhereRaw';
                        $sub->{$rawMethod}("COALESCE(first_name, '') || ' ' || COALESCE(last_name, '') ilike ?", [$pattern]);
                        continue;
                    }
                    $method = $index === 0 ? 'where' : 'orWhere';
                    $sub->{$method}($column, 'ilike', $pattern);
                }
            });
        }

        $sort = self::stringQuery($request, 'sort');
        if ($sort !== null && $sort !== '') {
            foreach (explode(',', $sort) as $token) {
                $token = trim($token);
                if ($token === '') {
                    continue;
                }

                $first = $token[0];
                $direction = $first === '-' ? 'desc' : 'asc';
                $apiField = ($first === '-' || $first === '+') ? substr($token, 1) : $token;

                if (isset($sortableFieldMap[$apiField])) {
                    $query->orderBy($sortableFieldMap[$apiField], $direction);
                }
            }
        }

        // 0件のコレクションでも不正な fields クエリを弾く
        self::stringQuery($request, 'fields');

        $length = max(1, (int) $request->query('length', 20));
        $page = max(1, (int) $request->query('page', 1));
        $offset = ($page - 1) * $length;

        return $query->limit($length)->offset($offset)->get();
    }

    /**
     * @param  array<string, mixed>  $record
     * @return array<string, mixed>
     */
    public static function project(array $record, Request $request): array
    {
        $fieldsParam = self::stringQuery($request, 'fields');
        if ($fieldsParam === null || trim($fieldsParam) === '') {
            return $record;
        }

        $fields = array_map('trim', explode(',', $fieldsParam));

        return array_intersect_key($record, array_flip($fields));
    }

    private static function stringQuery(Request $request, string $name): ?string
    {
        $value = $request->query($name);
        if ($value !== null && ! is_string($value)) {
            throw new HttpException(400, "Invalid query parameter: {$name} must be a string.");
        }

        return $value;
    }

    public static function error(string $message, int $status = 400): JsonResponse
    {
        return response()->json(['message' => $message], $status);
    }

    public static function notFound(): JsonResponse
    {
        return self::error('Not Found', 404);
    }
}
