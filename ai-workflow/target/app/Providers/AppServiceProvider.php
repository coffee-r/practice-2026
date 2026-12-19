<?php

namespace App\Providers;

use App\Models\User;
use Illuminate\Auth\Access\Response;
use Illuminate\Support\Facades\Gate;
use Illuminate\Support\ServiceProvider;

class AppServiceProvider extends ServiceProvider
{
    /**
     * Register any application services.
     */
    public function register(): void
    {
        //
    }

    /**
     * Bootstrap any application services.
     */
    public function boot(): void
    {
        // 管理画面のサービス（legacy の PRIV_SERVICES）。既定の役割で権限があるのは admin だけ。
        // 未ログインも 403 Forbidden（legacy の cannot() -> abort(403, 'Forbidden')）。
        Gate::define('manage-services', fn (?User $user): Response => $user?->role === 'admin'
            ? Response::allow()
            : Response::deny('Forbidden'));
    }
}
