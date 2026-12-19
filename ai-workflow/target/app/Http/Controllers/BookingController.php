<?php

namespace App\Http\Controllers;

use App\Models\Setting;
use App\UseCases\Booking\BookingAvailability;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use InvalidArgumentException;

/**
 * 予約画面の JS が呼ぶ空き時間の JSON（legacy の Booking::get_available_hours、get_unavailable_dates）。
 *
 * メソッドが違うと Laravel のルーティングが 405 を返す（DIV-S15-02）。
 * 予約の受け付けを止めているときは 403 の JSON（DIV-S15-03）。
 * エラーは bootstrap/app.php で {success: false, message} の JSON にする（DIV-S15-01 は却下）。
 */
class BookingController extends Controller
{
    public function __construct(private readonly BookingAvailability $booking) {}

    public function getAvailableHours(Request $request): JsonResponse
    {
        $this->abortIfBookingDisabled();

        $this->check($request, 'provider_id', ['string', 'numeric', 'null']);
        $this->check($request, 'service_id', ['numeric']);
        $this->check($request, 'selected_date', ['date']);
        $this->check($request, 'manage_mode', ['bool', 'null']);
        $this->check($request, 'appointment_id', ['numeric', 'null']);

        $providerId = $request->input('provider_id');

        // 提供者が選ばれていない（多くはシステムに提供者がいない）ときは空き時間なし。legacy の empty() と同じく '0' も空。
        if (empty($providerId)) {
            return response()->json([]);
        }

        // legacy は manage_mode をそのまま真偽として読む（文字列の 'false' も真）。
        // 型は引数の型へ変換させる（ID は数字の文字列でもよい。空の文字列は ConvertEmptyStringsToNull で null になっている）。
        return response()->json($this->booking->availableHours(
            $providerId,
            $request->input('service_id'),
            $request->input('selected_date'),
            $request->input('manage_mode') ? $request->input('appointment_id') : null,
        ));
    }

    public function getUnavailableDates(Request $request): JsonResponse
    {
        $this->abortIfBookingDisabled();

        $this->check($request, 'provider_id', ['string', 'numeric', 'null']);
        $this->check($request, 'service_id', ['numeric']);
        $this->check($request, 'appointment_id', ['numeric', 'null']);
        $this->check($request, 'manage_mode', ['bool', 'null']);
        $this->check($request, 'selected_date', ['date']);

        $manageMode = filter_var($request->input('manage_mode'), FILTER_VALIDATE_BOOLEAN);

        return response()->json($this->booking->unavailableDates(
            $request->input('provider_id'),
            $request->input('service_id'),
            $request->input('selected_date'),
            $manageMode ? $request->input('appointment_id') : null,
        ));
    }

    private function abortIfBookingDisabled(): void
    {
        $disabled = Setting::query()->where('name', 'disable_booking')->value('value');

        if ($disabled) {
            abort(403, 'Forbidden');
        }
    }

    /**
     * legacy の check() と同じ規則と文言で入力を確かめる。
     *
     * @param  list<string>  $types
     */
    private function check(Request $request, string $key, array $types): void
    {
        $value = $request->input($key);
        $nullable = in_array('null', $types, true);

        if ($value === null || $value === '') {
            if ($nullable) {
                return;
            }
            throw new InvalidArgumentException("Request parameter '{$key}' is required and cannot be empty.");
        }

        foreach ($types as $type) {
            if ($this->isOfType($value, $type)) {
                return;
            }
        }

        $readable = implode(' or ', array_filter($types, fn (string $t) => $t !== 'null'));

        throw new InvalidArgumentException("Request parameter '{$key}' must be of type {$readable}.");
    }

    private function isOfType(mixed $value, string $type): bool
    {
        return match ($type) {
            'numeric' => is_numeric($value),
            'string' => is_string($value),
            'bool' => is_bool($value) || in_array(strtolower($value), ['true', 'false', '0', '1', 'yes', 'no'], true),
            'date' => strtotime($value) !== false,
            default => false,
        };
    }
}
