<?php

namespace App\Http\Controllers;

use App\Models\Setting;
use App\UseCases\Booking\BookingCancellation;
use Illuminate\Contracts\View\View;
use Illuminate\Http\Request;
use InvalidArgumentException;
use Throwable;

/**
 * 予約の取り消し（legacy の Booking_cancellation::of）。公開で、CSRF の対象外（routes/web.php）。
 *
 * 判定の順: 予約の受け付けを止めていれば 403 → ハッシュが英数字以外を含めば 400 → POST 以外は 403 → 理由の検査
 * （なし、空、文字列以外は unexpected_issues の画面）→ 理由が "0" か空白だけなら 403（空白だけは DIV-S20-02）→
 * 回数制限 → 予約がなければ appointment_not_found の画面、あれば削除して appointment_cancelled の画面。
 * 途中の例外は記録して unexpected_issues の画面（200）にし、削除しない。
 * 4xx の本文は Laravel の既定（DIV-S20-04、DIV-S20-05）。
 */
class BookingCancellationController extends Controller
{
    public function __construct(private readonly BookingCancellation $cancellation) {}

    public function of(Request $request, string $hash): View
    {
        if ($this->setting('disable_booking')) {
            abort(403, 'Forbidden');
        }

        if (! preg_match('/^[a-zA-Z0-9]+$/', $hash)) {
            abort(400, 'Invalid appointment hash format.');
        }

        // メソッドの検査を理由の検査より先にする（GET に中の文言を見せない）
        if (! $request->isMethod('post')) {
            abort(403, 'Forbidden');
        }

        $reason = $request->input('cancellation_reason');

        // legacy の check('cancellation_reason', 'string') は例外を投げ、画面は unexpected_issues になる
        if (! is_string($reason) || $reason === '') {
            report(new InvalidArgumentException("Request parameter 'cancellation_reason' must be a non-empty string."));

            return $this->unexpectedIssues();
        }

        // 理由は必須（legacy の empty() で "0" は 403）。empty() が通してしまう空白だけの理由も弾く（DIV-S20-02）
        if ($reason === '0' || trim($reason) === '') {
            abort(403, 'Forbidden');
        }

        try {
            $this->cancellation->applyRateLimit((string) $request->ip());

            // メールにだけ使う。長さを切ってタグを外す（legacy と同じくバイトで 1000 まで）
            $reason = strip_tags(substr(trim($reason), 0, 1000));

            if (! $this->cancellation->cancel($hash, $reason)) {
                return $this->message('Appointment Not Found', 'The appointment you requested does not exist in the system database anymore.');
            }

            return view('booking.cancellation', $this->pageVars());
        } catch (Throwable $e) {
            report($e);

            return $this->unexpectedIssues();
        }
    }

    // 取り消せなかったので、取り消したとは伝えず、中の文言も見せない
    private function unexpectedIssues(): View
    {
        return $this->message('Unexpected Issues', 'The operation could not complete due to unexpected issues.');
    }

    private function message(string $title, string $text): View
    {
        return view('booking.message', $this->pageVars() + [
            'title' => $title,
            'text' => $text,
            'displayLoginButton' => (bool) $this->setting('display_login_button'),
        ]);
    }

    /**
     * @return array<string, string|null>
     */
    private function pageVars(): array
    {
        return [
            'companyColor' => $this->setting('company_color'),
            'googleAnalyticsCode' => $this->setting('google_analytics_code'),
            'matomoAnalyticsUrl' => $this->setting('matomo_analytics_url'),
            'matomoAnalyticsSiteId' => $this->setting('matomo_analytics_site_id'),
        ];
    }

    private function setting(string $name): ?string
    {
        $value = Setting::query()->where('name', $name)->value('value');

        return $value === null ? null : (string) $value;
    }
}
