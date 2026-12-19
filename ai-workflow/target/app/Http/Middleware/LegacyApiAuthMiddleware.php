<?php

namespace App\Http\Middleware;

use App\Models\Setting;
use App\Models\User;
use App\UseCases\Shared\ApiQuery;
use Closure;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Hash;
use Symfony\Component\HttpFoundation\Response;

class LegacyApiAuthMiddleware
{
    public function handle(Request $request, Closure $next): Response
    {
        $bearer = $request->bearerToken();
        if ($bearer !== null && $bearer !== '') {
            $apiToken = Setting::query()->where('name', 'api_token')->value('value');
            if (is_string($apiToken) && $apiToken !== '' && hash_equals($apiToken, $bearer)) {
                return $next($request);
            }
        }

        $username = $request->getUser();
        $password = $request->getPassword();

        if ($username === null || $username === '' || $password === null || $password === '') {
            return $this->unauthorized();
        }

        $user = User::query()
            ->where('username', $username)
            ->where('role', 'admin')
            ->first();

        if ($user === null || ! Hash::check($password, $user->password)) {
            return $this->unauthorized();
        }

        return $next($request);
    }

    private function unauthorized(): Response
    {
        return ApiQuery::error('You are not authorized to use the API.', 401)
            ->header('WWW-Authenticate', 'Basic realm="Easy!Appointments"');
    }
}
