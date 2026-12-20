<?php

use Illuminate\Foundation\Application;
use Illuminate\Foundation\Configuration\Exceptions;
use Illuminate\Foundation\Configuration\Middleware;
use Illuminate\Http\Request;
use Symfony\Component\HttpKernel\Exception\HttpExceptionInterface;

return Application::configure(basePath: dirname(__DIR__))
    ->withRouting(
        web: __DIR__.'/../routes/web.php',
        api: __DIR__.'/../routes/api.php',
        commands: __DIR__.'/../routes/console.php',
        health: '/up',
    )
    ->withMiddleware(function (Middleware $middleware): void {
        // 取り消しの理由は送られたまま読む（空白だけの理由を 403 で弾く。DIV-S20-02）
        $middleware->trimStrings(except: [fn (Request $request) => $request->is('booking_cancellation/*')]);
        $middleware->convertEmptyStringsToNull(except: [fn (Request $request) => $request->is('booking_cancellation/*')]);
    })
    ->withExceptions(function (Exceptions $exceptions): void {
        $exceptions->shouldRenderJsonWhen(
            fn (Request $request) => $request->is('api/*') || $request->expectsJson(),
        );

        // 画面の JS が呼ぶ /api/v1 以外のエンドポイントは {success: false, message} で返す（POL-002）。
        $exceptions->render(function (Throwable $e, Request $request) {
            if (! $request->is('localization/*', 'service_categories/*', 'booking/*')) {
                return null;
            }
            if ($e instanceof HttpExceptionInterface) {
                return response()->json(['success' => false, 'message' => $e->getMessage()], $e->getStatusCode(), $e->getHeaders());
            }
            $status = $e instanceof InvalidArgumentException ? 400 : 500;
            $message = $e instanceof InvalidArgumentException || $e instanceof RuntimeException
                ? $e->getMessage()
                : 'An error occurred while processing your request. Please try again later.';

            return response()->json(['success' => false, 'message' => $message], $status);
        });
    })->create();
