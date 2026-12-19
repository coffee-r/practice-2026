<?php

namespace App\Support;

use Illuminate\Database\Eloquent\Builder;
use Illuminate\Database\Eloquent\Collection;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Symfony\Component\HttpFoundation\Response;

class ApiQuery
{
    /**
     * @param  array<int, string>  $searchableColumns
     * @param  array<string, string>  $sortableFieldMap
     */
    public static function apply(
        Builder $query,
        Request $request,
        array $searchableColumns,
        array $sortableFieldMap,
    ): Collection {
        $keyword = $request->query('q');
        if (is_string($keyword) && $keyword !== '') {
            $query->where(function (Builder $sub) use ($searchableColumns, $keyword): void {
                foreach ($searchableColumns as $index => $column) {
                    if ($column === 'raw:full_name') {
                        $rawMethod = $index === 0 ? 'whereRaw' : 'orWhereRaw';
                        $sub->{$rawMethod}("COALESCE(first_name, '') || ' ' || COALESCE(last_name, '') ilike ?", ['%' . $keyword . '%']);
                        continue;
                    }
                    $method = $index === 0 ? 'where' : 'orWhere';
                    $sub->{$method}($column, 'ilike', '%' . $keyword . '%');
                }
            });
        }

        $sort = $request->query('sort');
        if (is_string($sort) && $sort !== '') {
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
        $fieldsParam = $request->query('fields');
        if (! is_string($fieldsParam) || trim($fieldsParam) === '') {
            return $record;
        }

        $fields = array_map('trim', explode(',', $fieldsParam));

        return array_intersect_key($record, array_flip($fields));
    }

    public static function error(string $message, int $status = 400): JsonResponse
    {
        return self::problem($status, $message);
    }

    public static function notFound(): JsonResponse
    {
        return self::problem(404);
    }

    /**
     * RFC 9457 の problem details（application/problem+json）を返す。
     */
    public static function problem(int $status, ?string $detail = null): JsonResponse
    {
        $body = [
            'type' => 'about:blank',
            'title' => Response::$statusTexts[$status] ?? 'Unknown Error',
            'status' => $status,
        ];
        if ($detail !== null && $detail !== '') {
            $body['detail'] = $detail;
        }

        return response()->json($body, $status, ['Content-Type' => 'application/problem+json']);
    }
}
