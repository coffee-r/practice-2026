<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Attributes\Hidden;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

#[Hidden(['password', 'google_token', 'caldav_password'])]
class UserSetting extends Model
{
    public $timestamps = false;

    protected $primaryKey = 'user_id';

    public $incrementing = false;

    protected $fillable = [
        'user_id',
        'username',
        'password',
        'working_plan',
        'working_plan_exceptions',
        'notifications',
        'google_sync',
        'google_token',
        'google_calendar',
        'caldav_sync',
        'caldav_url',
        'caldav_username',
        'caldav_password',
        'sync_past_days',
        'sync_future_days',
        'calendar_view',
    ];

    protected function casts(): array
    {
        return [
            'notifications' => 'boolean',
            'google_sync' => 'boolean',
            'caldav_sync' => 'boolean',
            'sync_past_days' => 'integer',
            'sync_future_days' => 'integer',
        ];
    }

    /**
     * @return BelongsTo<User, $this>
     */
    public function user(): BelongsTo
    {
        return $this->belongsTo(User::class, 'user_id');
    }
}
