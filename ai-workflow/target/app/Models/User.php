<?php

namespace App\Models;

use Database\Factories\UserFactory;
use Illuminate\Database\Eloquent\Attributes\Fillable;
use Illuminate\Database\Eloquent\Attributes\Hidden;
use Illuminate\Database\Eloquent\Factories\HasFactory;
use Illuminate\Database\Eloquent\Relations\BelongsToMany;
use Illuminate\Database\Eloquent\Relations\HasOne;
use Illuminate\Foundation\Auth\User as Authenticatable;
use Illuminate\Notifications\Notifiable;

#[Fillable([
    'name', 'username', 'email', 'password', 'role',
    'first_name', 'last_name', 'mobile_number', 'phone_number',
    'address', 'city', 'state', 'zip_code', 'notes',
    'timezone', 'language',
    'custom_field_1', 'custom_field_2', 'custom_field_3', 'custom_field_4', 'custom_field_5',
    'is_private', 'ldap_dn',
])]
#[Hidden(['password', 'remember_token'])]
class User extends Authenticatable
{
    /** @use HasFactory<UserFactory> */
    use HasFactory, Notifiable;

    protected function casts(): array
    {
        return [
            'email_verified_at' => 'datetime',
            'password' => 'hashed',
            'is_private' => 'boolean',
        ];
    }

    /**
     * @return HasOne<UserSetting, $this>
     */
    public function userSettings(): HasOne
    {
        return $this->hasOne(UserSetting::class, 'user_id');
    }

    /**
     * @return BelongsToMany<Service, $this>
     */
    public function services(): BelongsToMany
    {
        return $this->belongsToMany(Service::class, 'services_providers', 'user_id', 'service_id');
    }

    /**
     * @return BelongsToMany<User, $this>
     */
    public function managedProviders(): BelongsToMany
    {
        return $this->belongsToMany(User::class, 'secretaries_providers', 'secretary_id', 'provider_id');
    }
}
