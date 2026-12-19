<?php

use App\Http\Controllers\LocalizationController;
use App\Http\Controllers\ServiceCategoryController;
use Illuminate\Foundation\Http\Middleware\ValidateCsrfToken;
use Illuminate\Support\Facades\Route;

Route::get('/', function () {
    return view('welcome');
});

// 管理画面のサービスカテゴリの AJAX。ログインのセッションと権限が要り、POST は CSRF を見る。
Route::middleware('can:manage-services')->prefix('service_categories')->group(function (): void {
    Route::post('/search', [ServiceCategoryController::class, 'search']);
    Route::post('/store', [ServiceCategoryController::class, 'store']);
    Route::get('/find', [ServiceCategoryController::class, 'find']);
    Route::post('/update', [ServiceCategoryController::class, 'update']);
    Route::post('/destroy', [ServiceCategoryController::class, 'destroy']);
});

// 予約画面の JS が $.post で呼ぶ。legacy と同じく CSRF の対象外。
Route::post('/localization/change_language', [LocalizationController::class, 'changeLanguage'])
    ->withoutMiddleware(ValidateCsrfToken::class);
