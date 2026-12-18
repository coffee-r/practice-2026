<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

class Appointment extends Model
{
    protected $fillable = [
        'book_datetime',
        'start_datetime',
        'end_datetime',
        'location',
        'meeting_link',
        'notes',
        'hash',
        'color',
        'status',
        'is_unavailability',
        'provider_id',
        'customer_id',
        'service_id',
        'id_google_calendar',
        'id_caldav_calendar',
    ];

    protected function casts(): array
    {
        return [
            'is_unavailability' => 'boolean',
            'provider_id' => 'integer',
            'customer_id' => 'integer',
            'service_id' => 'integer',
        ];
    }

    public function provider(): BelongsTo
    {
        return $this->belongsTo(User::class, 'provider_id');
    }

    public function customer(): BelongsTo
    {
        return $this->belongsTo(User::class, 'customer_id');
    }

    public function service(): BelongsTo
    {
        return $this->belongsTo(Service::class, 'service_id');
    }

    /**
     * @return array<string, mixed>
     */
    public function toAppointmentApiArray(): array
    {
        return [
            'id' => (int) $this->id,
            'book' => $this->book_datetime,
            'start' => $this->start_datetime,
            'end' => $this->end_datetime,
            'hash' => $this->hash,
            'color' => $this->color,
            'status' => $this->status,
            'location' => $this->location,
            'notes' => $this->notes,
            'customerId' => $this->customer_id !== null ? (int) $this->customer_id : null,
            'providerId' => $this->provider_id !== null ? (int) $this->provider_id : null,
            'serviceId' => $this->service_id !== null ? (int) $this->service_id : null,
            'meetingLink' => $this->meeting_link,
            'googleCalendarId' => $this->id_google_calendar,
            'caldavCalendarId' => $this->id_caldav_calendar,
        ];
    }

    /**
     * @return array<string, mixed>
     */
    public function toUnavailabilityApiArray(): array
    {
        return [
            'id' => (int) $this->id,
            'book' => $this->book_datetime,
            'start' => $this->start_datetime,
            'end' => $this->end_datetime,
            'hash' => $this->hash,
            'location' => $this->location,
            'notes' => $this->notes,
            'providerId' => $this->provider_id !== null ? (int) $this->provider_id : null,
            'googleCalendarId' => $this->id_google_calendar,
            'caldavCalendarId' => $this->id_caldav_calendar,
        ];
    }
}
