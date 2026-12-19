<?php

namespace App\UseCases\Booking;

use App\Models\Service;
use App\Models\User;
use App\Services\AvailabilityService;
use Carbon\CarbonImmutable;
use DateTimeImmutable;
use Illuminate\Support\Collection;
use InvalidArgumentException;
use TypeError;

/**
 * 予約画面の空き時間と空いていない日（legacy の Booking::get_available_hours、get_unavailable_dates）。
 */
class BookingAvailability
{
    /** 予約画面の「どの提供者でもよい」（legacy の ANY_PROVIDER）。 */
    public const ANY_PROVIDER = 'any-provider';

    public function __construct(private readonly AvailabilityService $availability) {}

    /**
     * 選んだ日の空き時間。
     *
     * @return list<string>
     */
    public function availableHours(string $providerId, int $serviceId, string $date, ?int $excludeAppointmentId): array
    {
        $service = $this->findService($serviceId);

        if ($providerId !== self::ANY_PROVIDER) {
            return $this->hoursOf($date, $service, $this->findProvider($providerId), $excludeAppointmentId);
        }

        $hours = [];
        foreach ($this->providersOffering($serviceId) as $provider) {
            $hours = array_merge($hours, $this->hoursOf($date, $service, $provider, $excludeAppointmentId));
        }

        $hours = array_unique($hours);
        sort($hours);

        return $hours;
    }

    /**
     * 選んだ日の月で、どの提供者にも空き時間がない日。月の全部がそうなら is_month_unavailable。
     *
     * @return list<string>|array{is_month_unavailable: true}
     */
    public function unavailableDates(?string $providerId, int $serviceId, string $selectedDate, ?int $excludeAppointmentId): array
    {
        $month = new DateTimeImmutable($selectedDate);
        $days = (int) $month->format('t');
        $today = CarbonImmutable::today(); // Carbon で読む（テストで固定できるように）

        $service = $this->findService($serviceId);

        // 過去の日は空き時間を数えずに空いていない日とする。
        $unavailable = [];
        $future = [];
        for ($day = 1; $day <= $days; $day++) {
            $date = new DateTimeImmutable($month->format('Y-m-').$day);
            if ($date < $today) {
                $unavailable[] = $date->format('Y-m-d');
            } else {
                $future[] = $date->format('Y-m-d');
            }
        }

        // 提供者は数える日があるときだけ探す（月がすべて過去なら存在しない ID でも 400 にならない。legacy と同じ）。
        if ($future !== []) {
            $providers = $providerId === self::ANY_PROVIDER
                ? $this->providersOffering($serviceId)
                : collect([$this->findProvider($providerId)]);

            foreach ($future as $date) {
                if (! $this->anyHours($date, $service, $providers, $excludeAppointmentId)) {
                    $unavailable[] = $date;
                }
            }
        }

        if (count($unavailable) === $days) {
            return ['is_month_unavailable' => true];
        }

        return $unavailable;
    }

    /**
     * @param  Collection<int, User>  $providers
     */
    private function anyHours(string $date, Service $service, Collection $providers, ?int $excludeAppointmentId): bool
    {
        foreach ($providers as $provider) {
            if ($this->hoursOf($date, $service, $provider, $excludeAppointmentId) !== []) {
                return true;
            }
        }

        return false;
    }

    /**
     * @return array<int, string>
     */
    private function hoursOf(string $date, Service $service, User $provider, ?int $excludeAppointmentId): array
    {
        // legacy は1人ずつのサービスのときだけ日付の形を確かめる（Availability::get_available_periods）。
        if ($service->attendants_number <= 1 && ! preg_match('/^\d{4}-\d{2}-\d{2}$/', $date)) {
            throw new InvalidArgumentException('Invalid date format provided.');
        }

        return $this->availability->getAvailableHours($date, $service, $provider, null, $excludeAppointmentId);
    }

    private function findService(int $serviceId): Service
    {
        return Service::query()->find($serviceId)
            ?? throw new InvalidArgumentException('The provided service ID was not found in the database: '.$serviceId);
    }

    /**
     * 提供者でない利用者の ID も見つからないとみなす（DIV-S15-04）。
     */
    private function findProvider(?string $providerId): User
    {
        // legacy の Providers_model::find(int) は数でない ID（null を含む）で TypeError（500）になる。
        if (! is_numeric($providerId)) {
            throw new TypeError('The provider ID must be numeric.');
        }

        return User::query()->with('userSettings')->where('role', 'provider')->find($providerId)
            ?? throw new InvalidArgumentException('The provided provider ID was not found in the database: '.(int) $providerId);
    }

    /**
     * 公開の提供者のうち、そのサービスを持つもの（legacy の get_available_providers(true) を絞ったもの）。
     * legacy は名前の順に並べるが、空き時間は合わせて並べ直し、空いていない日は1人でも空けば決まるので、順は結果に効かない。
     *
     * @return Collection<int, User>
     */
    private function providersOffering(int $serviceId): Collection
    {
        return User::query()
            ->with('userSettings')
            ->where('role', 'provider')
            ->where('is_private', false)
            ->whereHas('services', fn ($q) => $q->where('services.id', $serviceId))
            ->get();
    }
}
