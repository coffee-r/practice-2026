<?php

use App\Http\Controllers\LocalizationController;
use Illuminate\Foundation\Http\Middleware\ValidateCsrfToken;
use Illuminate\Support\Facades\Route;

Route::get('/', function () {
    return view('welcome');
});

// 予約画面の JS が $.post で呼ぶ。legacy と同じく CSRF の対象外。
Route::post('/localization/change_language', [LocalizationController::class, 'changeLanguage'])
    ->withoutMiddleware(ValidateCsrfToken::class);
