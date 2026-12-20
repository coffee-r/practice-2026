<?php

namespace App\Mail;

use App\Models\Appointment;
use App\Models\Service;
use App\Models\User;
use Carbon\CarbonImmutable;
use Illuminate\Mail\Mailable;
use Illuminate\Mail\Mailables\Address;
use Illuminate\Mail\Mailables\Content;
use Illuminate\Mail\Mailables\Envelope;

/**
 * 予約の取り消しの通知メール（legacy の Email_messages::send_appointment_deleted と emails/appointment_deleted_email）。
 * 日時は提供者の時刻帯で読み、受け取る人の時刻帯が違えばその時刻帯に直す。
 */
class AppointmentDeletedMail extends Mailable
{
    public readonly string $start;

    public readonly string $end;

    /**
     * @param  array<string, string|null>  $settings
     */
    public function __construct(
        public readonly Appointment $appointment,
        public readonly Service $service,
        public readonly User $provider,
        public readonly User $customer,
        public readonly array $settings,
        public readonly string $reason,
        public readonly ?string $timezone,
    ) {
        $providerTimezone = (string) ($provider->timezone ?: 'UTC');
        $start = CarbonImmutable::parse((string) $appointment->start_datetime, $providerTimezone);
        $end = CarbonImmutable::parse((string) $appointment->end_datetime, $providerTimezone);

        if ($timezone && $timezone !== $providerTimezone) {
            $start = $start->setTimezone($timezone);
            $end = $end->setTimezone($timezone);
        }

        $this->start = $start->format('Y-m-d H:i:s');
        $this->end = $end->format('Y-m-d H:i:s');
    }

    public function envelope(): Envelope
    {
        $from = $this->settings['company_email'] ?? null;

        return new Envelope(
            from: $from ? new Address($from, (string) ($this->settings['company_name'] ?? '')) : null,
            subject: 'Appointment Cancelled',
        );
    }

    public function content(): Content
    {
        return new Content(view: 'emails.appointment_deleted');
    }
}
