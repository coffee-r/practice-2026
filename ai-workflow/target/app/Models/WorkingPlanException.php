<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;

class WorkingPlanException extends Model
{
    protected $fillable = [
        'start_date',
        'end_date',
        'start_time',
        'end_time',
        'breaks',
        'provider_id',
    ];

    protected function casts(): array
    {
        return [
            'provider_id' => 'integer',
        ];
    }

    /**
     * @return array<string, mixed>
     */
    public function toApiArray(): array
    {
        return [
            'id' => (int) $this->id,
            'startDate' => $this->start_date,
            'endDate' => $this->end_date,
            'startTime' => $this->start_time,
            'endTime' => $this->end_time,
            'breaks' => $this->breaks ? json_decode($this->breaks, true) : [],
            'providerId' => (int) $this->provider_id,
        ];
    }
}
