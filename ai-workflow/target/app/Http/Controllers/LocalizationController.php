<?php

namespace App\Http\Controllers;

use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use InvalidArgumentException;
use RuntimeException;

/**
 * 予約画面の言語の切り替え（legacy の Localization::change_language）。
 *
 * POST 以外は Laravel のルーティングが 405 を返す（DIV-S14-02）。
 * エラーは bootstrap/app.php で {success: false, message} の JSON にする（POL-002）。
 */
class LocalizationController extends Controller
{
    public function changeLanguage(Request $request): JsonResponse
    {
        $language = $request->input('language');

        if ($language === null || $language === '') {
            throw new InvalidArgumentException("Request parameter 'language' is required and cannot be empty.");
        }

        if (! is_string($language)) {
            throw new InvalidArgumentException("Request parameter 'language' must be of type string.");
        }

        if ($language === '0') {
            // legacy の empty() は '0' も空とみなす。
            throw new InvalidArgumentException('Invalid language parameter.');
        }

        // 英数字、アンダースコア、ハイフンだけを残す（legacy と同じ）。
        $language = (string) preg_replace('/[^a-zA-Z0-9_-]/', '', $language);

        /** @var list<string> $available */
        $available = config('localization.available_languages');

        if (! in_array($language, $available, true)) {
            throw new RuntimeException('Translations for the given language does not exist.');
        }

        $request->session()->put('language', $language);
        app()->setLocale($language);

        return response()->json(['success' => true]);
    }
}
