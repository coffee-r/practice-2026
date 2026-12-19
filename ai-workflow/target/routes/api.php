<?php

use App\Http\Controllers\Api\V1\AdminController;
use App\Http\Controllers\Api\V1\BlockedPeriodController;
use App\Http\Controllers\Api\V1\CustomerController;
use App\Http\Controllers\Api\V1\ProviderController;
use App\Http\Controllers\Api\V1\SecretaryController;
use App\Http\Controllers\Api\V1\ServiceCategoryController;
use App\Http\Controllers\Api\V1\ServiceController;
use App\Http\Controllers\Api\V1\SettingController;
use App\Http\Controllers\Api\V1\WebhookController;
use App\Http\Middleware\LegacyApiAuthMiddleware;
use Illuminate\Support\Facades\Route;

Route::prefix('v1')
    ->middleware(LegacyApiAuthMiddleware::class)
    ->group(function (): void {
        Route::apiResource('service_categories', ServiceCategoryController::class)
            ->whereNumber('service_category');
        Route::apiResource('services', ServiceController::class);

        Route::get('/settings', [SettingController::class, 'index']);
        Route::get('/settings/{name}', [SettingController::class, 'show']);
        Route::put('/settings/{name}', [SettingController::class, 'update']);

        Route::apiResource('blocked_periods', BlockedPeriodController::class);
        Route::apiResource('webhooks', WebhookController::class);

        Route::apiResource('customers', CustomerController::class);
        Route::apiResource('admins', AdminController::class);
        Route::apiResource('secretaries', SecretaryController::class);
        Route::apiResource('providers', ProviderController::class);

        Route::apiResource('unavailabilities', \App\Http\Controllers\Api\V1\UnavailabilityController::class);
        Route::apiResource('working_plan_exceptions', \App\Http\Controllers\Api\V1\WorkingPlanExceptionController::class);
        Route::apiResource('appointments', \App\Http\Controllers\Api\V1\AppointmentController::class);
        Route::get('/availabilities', [\App\Http\Controllers\Api\V1\AvailabilityController::class, 'get']);
    });
