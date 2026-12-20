<?php

use App\Http\Controllers\BookingCancellationController;
use App\Http\Controllers\BookingController;
use App\Http\Controllers\LocalizationController;
use App\Http\Controllers\ServiceCategoryController;
use Illuminate\Foundation\Http\Middleware\PreventRequestForgery;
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
// web グループの CSRF は PreventRequestForgery（ValidateCsrfToken はその子クラスなので、それを外しても外れない）。
Route::post('/localization/change_language', [LocalizationController::class, 'changeLanguage'])
    ->withoutMiddleware(PreventRequestForgery::class);

// 予約画面の JS が呼ぶ空き時間の JSON。公開で、legacy と同じく CSRF の対象外。
Route::post('/booking/get_available_hours', [BookingController::class, 'getAvailableHours'])
    ->withoutMiddleware(PreventRequestForgery::class);
Route::get('/booking/get_unavailable_dates', [BookingController::class, 'getUnavailableDates']);

// 予約の取り消し。公開で、legacy と同じく CSRF の対象外。POST 以外も受けて 403 にする（legacy の判定の順を保つ）。
Route::any('/booking_cancellation/of/{hash}', [BookingCancellationController::class, 'of'])
    ->withoutMiddleware(PreventRequestForgery::class);
