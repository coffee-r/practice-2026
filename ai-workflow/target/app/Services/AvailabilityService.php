<?php

namespace App\Services;

use App\Models\Appointment;
use App\Models\BlockedPeriod;
use App\Models\Service;
use App\Models\Setting;
use App\Models\User;
use App\Models\WorkingPlanException;
use DateInterval;
use DatePeriod;
use DateTime;
use DateTimeImmutable;
use DateTimeZone;
use Illuminate\Support\Carbon;

class AvailabilityService
{
    /**
     * @param  int|null  $excludeAppointmentId  予約の変更（manage mode）で、変更する予約そのものを空きの計算から外す。
     * @return array<int, string>
     */
    public function getAvailableHours(string $date, Service $service, User $provider, ?DateTime $now = null, ?int $excludeAppointmentId = null): array
    {
        $isEntireBlocked = BlockedPeriod::query()
            ->where('start_datetime', '<=', $date . ' 00:00:00')
            ->where('end_datetime', '>=', $date . ' 23:59:00')
            ->exists();

        if ($isEntireBlocked) {
            return [];
        }

        $datePlan = $this->resolveDateWorkingPlan($date, $provider);
        if ($datePlan === null) {
            return [];
        }

        $blockedPeriods = BlockedPeriod::query()
            ->where(function ($q) use ($date): void {
                $q->whereRaw('DATE(start_datetime) <= ? AND DATE(end_datetime) >= ?', [$date, $date])
                    ->orWhereRaw('DATE(start_datetime) >= ? AND DATE(end_datetime) <= ?', [$date, $date]);
            })
            ->get()
            ->map(fn (BlockedPeriod $bp) => ['start_datetime' => $bp->start_datetime, 'end_datetime' => $bp->end_datetime])
            ->all();

        if ($service->attendants_number > 1) {
            $hours = $this->computeMultiAttendantHours($date, $service, $provider, $datePlan, $blockedPeriods, $excludeAppointmentId);
        } else {
            $periods = $this->computeSingleAttendantPeriods($date, $provider, $datePlan, $blockedPeriods, $excludeAppointmentId);
            $hours = $this->generateHoursFromPeriods($date, $service, $periods);
        }

        $tz = new DateTimeZone($provider->timezone ?: 'UTC');
        // 今は Carbon で読む（テストと採取で固定できるように。tests/TestCase.php の freezeClock）
        $refNow = DateTimeImmutable::createFromInterface($now ?? Carbon::now($tz));

        $hours = $this->applyAdvanceTimeout($date, $hours, $tz, $refNow);

        return $this->applyFutureBookingLimit($date, $hours, $tz, $refNow);
    }

    private function at(string $date, string $time, ?DateTimeZone $tz = null): DateTimeImmutable
    {
        return new DateTimeImmutable("{$date} {$time}", $tz);
    }

    private function slotInterval(Service $service): DateInterval
    {
        $minutes = max(1, $service->slot_interval ?: 15);

        return new DateInterval("PT{$minutes}M");
    }

    private function slotDuration(Service $service): DateInterval
    {
        return new DateInterval("PT{$service->duration}M");
    }

    /**
     * @return array<string, mixed>|null
     */
    private function resolveDateWorkingPlan(string $date, User $provider): ?array
    {
        $settings = $provider->userSettings;
        $workingPlan = ($settings && $settings->working_plan) ? json_decode($settings->working_plan, true) : [];
        $workingDay = strtolower(date('l', strtotime($date)));
        $datePlan = $workingPlan[$workingDay] ?? null;

        $exceptions = WorkingPlanException::query()
            ->where('provider_id', $provider->id)
            ->orderBy('start_date')
            ->get();

        $exceptionsMap = [];
        foreach ($exceptions as $ex) {
            $start = new DateTime($ex->start_date);
            $end = (new DateTime($ex->end_date))->modify('+1 day');
            foreach (new DatePeriod($start, new DateInterval('P1D'), $end) as $d) {
                $ds = $d->format('Y-m-d');
                if (empty($ex->start_time)) {
                    $exceptionsMap[$ds] = null;
                } else {
                    $exceptionsMap[$ds] = [
                        'start' => substr((string) $ex->start_time, 0, 5),
                        'end' => substr((string) $ex->end_time, 0, 5),
                        'breaks' => $ex->breaks ? json_decode($ex->breaks, true) : [],
                    ];
                }
            }
        }

        if (array_key_exists($date, $exceptionsMap)) {
            return $exceptionsMap[$date];
        }

        return $datePlan;
    }

    /**
     * @param  array<string, mixed>  $datePlan
     * @param  array<int, array<string, string>>  $blockedPeriods
     * @return array<int, array{start: string, end: string}>
     */
    private function computeSingleAttendantPeriods(string $date, User $provider, array $datePlan, array $blockedPeriods, ?int $excludeAppointmentId): array
    {
        $periods = [['start' => $datePlan['start'], 'end' => $datePlan['end']]];
        $dayStart = new DateTime($datePlan['start']);
        $dayEnd = new DateTime($datePlan['end']);

        foreach ($datePlan['breaks'] ?? [] as $break) {
            $bStart = max(new DateTime($break['start']), $dayStart);
            $bEnd = min(new DateTime($break['end']), $dayEnd);
            if ($bStart >= $bEnd) {
                continue;
            }
            $periods = $this->subtractTimeWindow($periods, $bStart->format('H:i'), $bEnd->format('H:i'));
        }

        $events = Appointment::query()
            ->where('provider_id', $provider->id)
            ->whereRaw('DATE(start_datetime) <= ?', [$date])
            ->whereRaw('DATE(end_datetime) >= ?', [$date])
            ->when($excludeAppointmentId, fn ($q) => $q->where('id', '!=', $excludeAppointmentId))
            ->get()
            ->map(fn (Appointment $a) => ['start_datetime' => $a->start_datetime, 'end_datetime' => $a->end_datetime])
            ->all();

        foreach (array_merge($events, $blockedPeriods) as $ev) {
            $evStart = new DateTime($ev['start_datetime']);
            $evEnd = new DateTime($ev['end_datetime']);
            if ($evStart >= $evEnd) {
                continue;
            }
            $periods = $this->subtractDatetimeWindow($periods, $date, $evStart, $evEnd);
        }

        return $periods;
    }

    /**
     * @param  array<int, array{start: string, end: string}>  $periods
     * @return array<int, array{start: string, end: string}>
     */
    private function subtractTimeWindow(array $periods, string $bStartStr, string $bEndStr): array
    {
        $bStart = new DateTime($bStartStr);
        $bEnd = new DateTime($bEndStr);
        $next = [];
        foreach ($periods as $p) {
            $pStart = new DateTime($p['start']);
            $pEnd = new DateTime($p['end']);
            if ($bStart > $pStart && $bStart < $pEnd) {
                $next[] = ['start' => $pStart->format('H:i'), 'end' => $bStart->format('H:i')];
            }
            if ($bEnd > $pStart && $bEnd < $pEnd) {
                $next[] = ['start' => $bEnd->format('H:i'), 'end' => $pEnd->format('H:i')];
            }
            if ($bEnd <= $pStart || $bStart >= $pEnd) {
                $next[] = $p;
            }
        }

        return $next;
    }

    /**
     * @param  array<int, array{start: string, end: string}>  $periods
     * @return array<int, array{start: string, end: string}>
     */
    private function subtractDatetimeWindow(array $periods, string $date, DateTime $evStart, DateTime $evEnd): array
    {
        $next = [];
        foreach ($periods as $p) {
            $pStart = $this->at($date, $p['start']);
            $pEnd = $this->at($date, $p['end']);

            if ($evEnd <= $pStart || $evStart >= $pEnd) {
                $next[] = $p;
                continue;
            }
            if ($evStart > $pStart) {
                $next[] = ['start' => $pStart->format('H:i'), 'end' => $evStart->format('H:i')];
            }
            if ($evEnd < $pEnd) {
                $next[] = ['start' => $evEnd->format('H:i'), 'end' => $pEnd->format('H:i')];
            }
        }

        return $next;
    }

    /**
     * @param  array<int, array{start: string, end: string}>  $periods
     * @return array<int, string>
     */
    private function generateHoursFromPeriods(string $date, Service $service, array $periods): array
    {
        $hours = [];
        $interval = $this->slotInterval($service);
        $duration = $this->slotDuration($service);

        foreach ($periods as $period) {
            $current = $this->at($date, $period['start']);
            $end = $this->at($date, $period['end']);

            while (true) {
                $slotEnd = $current->add($duration);
                if ($slotEnd > $end) {
                    break;
                }
                $hours[] = $current->format('H:i');
                $current = $current->add($interval);
            }
        }

        return $hours;
    }

    /**
     * @param  array<string, mixed>  $datePlan
     * @param  array<int, array<string, string>>  $blockedPeriods
     * @return array<int, string>
     */
    private function computeMultiAttendantHours(string $date, Service $service, User $provider, array $datePlan, array $blockedPeriods, ?int $excludeAppointmentId): array
    {
        $periods = [['start' => $datePlan['start'], 'end' => $datePlan['end']]];
        foreach ($datePlan['breaks'] ?? [] as $break) {
            $periods = $this->subtractTimeWindow($periods, $break['start'], $break['end']);
        }

        $unavailabilities = Appointment::query()
            ->where('provider_id', $provider->id)
            ->where('is_unavailability', true)
            ->whereRaw('DATE(start_datetime) <= ?', [$date])
            ->whereRaw('DATE(end_datetime) >= ?', [$date])
            ->get()
            ->map(fn (Appointment $a) => ['start_datetime' => $a->start_datetime, 'end_datetime' => $a->end_datetime])
            ->all();

        foreach (array_merge($unavailabilities, $blockedPeriods) as $ev) {
            $periods = $this->subtractDatetimeWindow($periods, $date, new DateTime($ev['start_datetime']), new DateTime($ev['end_datetime']));
        }

        $hours = [];
        $interval = $this->slotInterval($service);
        $duration = $this->slotDuration($service);

        foreach ($periods as $p) {
            $slotStart = $this->at($date, $p['start']);
            $periodEnd = $this->at($date, $p['end']);

            while (true) {
                $slotEnd = $slotStart->add($duration);
                if ($slotEnd > $periodEnd) {
                    break;
                }
                $sStr = $slotStart->format('Y-m-d H:i:s');
                $eStr = $slotEnd->format('Y-m-d H:i:s');

                $otherCount = Appointment::query()
                    ->where('provider_id', $provider->id)
                    ->where('is_unavailability', false)
                    ->where('service_id', '!=', $service->id)
                    ->where('start_datetime', '<', $eStr)
                    ->where('end_datetime', '>', $sStr)
                    ->when($excludeAppointmentId, fn ($q) => $q->where('id', '!=', $excludeAppointmentId))
                    ->count();

                if ($otherCount === 0) {
                    $sameCount = Appointment::query()
                        ->where('provider_id', $provider->id)
                        ->where('is_unavailability', false)
                        ->where('service_id', $service->id)
                        ->where('start_datetime', '<', $eStr)
                        ->where('end_datetime', '>', $sStr)
                        ->when($excludeAppointmentId, fn ($q) => $q->where('id', '!=', $excludeAppointmentId))
                        ->count();

                    if ($sameCount < $service->attendants_number) {
                        $hours[] = $slotStart->format('H:i');
                    }
                }

                $slotStart = $slotStart->add($interval);
            }
        }

        return $hours;
    }

    /**
     * @param  array<int, string>  $hours
     * @return array<int, string>
     */
    private function applyAdvanceTimeout(string $date, array $hours, DateTimeZone $tz, DateTimeImmutable $now): array
    {
        $raw = Setting::query()->where('name', 'book_advance_timeout')->value('value');
        $timeout = is_numeric($raw) ? max(0, (int) $raw) : 0;
        $threshold = $now->modify("+{$timeout} minutes");

        $filtered = [];
        foreach ($hours as $h) {
            $slotDt = $this->at($date, $h, $tz);
            if ($slotDt->getTimestamp() > $threshold->getTimestamp()) {
                $filtered[] = $h;
            }
        }
        sort($filtered, SORT_STRING);

        return $filtered;
    }

    /**
     * @param  array<int, string>  $hours
     * @return array<int, string>
     */
    private function applyFutureBookingLimit(string $date, array $hours, DateTimeZone $tz, DateTimeImmutable $now): array
    {
        $raw = Setting::query()->where('name', 'future_booking_limit')->value('value');
        $limit = is_numeric($raw) ? max(0, (int) $raw) : 90;
        $threshold = $now->modify("+{$limit} days");
        $selected = new DateTimeImmutable($date, $tz);

        return $threshold > $selected ? $hours : [];
    }
}
