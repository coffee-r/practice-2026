<?php

namespace App\ApiClients;

use App\Models\UserSetting;
use Illuminate\Http\Client\PendingRequest;
use Illuminate\Http\Client\RequestException;
use Illuminate\Support\Facades\Http;
use RuntimeException;

/**
 * 提供者の外部カレンダー（Google、CalDAV）の予定を消す（legacy の Google_sync::delete_appointment、Caldav_sync::delete_event）。
 */
class ExternalCalendarClient
{
    private const string GOOGLE_TOKEN_URL = 'https://oauth2.googleapis.com/token';

    private const string GOOGLE_EVENTS_URL = 'https://www.googleapis.com/calendar/v3/calendars/%s/events/%s';

    /**
     * 保存済みの refresh_token で新しいアクセストークンを取り、提供者のカレンダーから予定を消す。
     */
    public function deleteGoogleEvent(UserSetting $settings, string $eventId): void
    {
        $token = json_decode((string) $settings->google_token, true);

        if (! is_array($token) || empty($token['refresh_token'])) {
            throw new RuntimeException('No google token available for the provider: '.$settings->user_id);
        }

        $accessToken = Http::asForm()->post(self::GOOGLE_TOKEN_URL, [
            'grant_type' => 'refresh_token',
            'refresh_token' => $token['refresh_token'],
            'client_id' => config('services.google.client_id'),
            'client_secret' => config('services.google.client_secret'),
        ])->throw()->json('access_token');

        Http::withToken((string) $accessToken)
            ->delete(sprintf(self::GOOGLE_EVENTS_URL, rawurlencode((string) $settings->google_calendar), rawurlencode($eventId)))
            ->throw();
    }

    /**
     * CalDAV サーバーから予定を消す。<uid>.ics が 404 なら UID で URI を探して消し直す。
     */
    public function deleteCaldavEvent(UserSetting $settings, string $eventId): void
    {
        $base = (string) $settings->caldav_url;
        $this->assertSafeUrl($base);

        $client = $this->caldavRequest($settings);
        $uri = rtrim($base, '/').'/'.$eventId.'.ics';

        try {
            $client->delete($uri)->throw();
        } catch (RequestException $e) {
            if ($e->response->status() !== 404) {
                throw $e;
            }

            $existing = $this->findEventUri($client, $base, $eventId);
            if ($existing === null || $existing === $uri) {
                throw $e;
            }

            $client->delete($existing)->throw();
        }
    }

    private function caldavRequest(UserSetting $settings): PendingRequest
    {
        $request = Http::withoutRedirecting()->connectTimeout(15)->timeout(30);

        if ($settings->caldav_username && $settings->caldav_password) {
            $request = $request->withBasicAuth((string) $settings->caldav_username, (string) $settings->caldav_password);
        }

        return $request;
    }

    /**
     * UID で予定の URI を探す（取り込んだ予定は <uid>.ics でない URI にあることがある）。繰り返しの1回分は探さない。
     */
    private function findEventUri(PendingRequest $client, string $base, string $eventId): ?string
    {
        if (str_contains($eventId, '-RECURRENCE-')) {
            return null;
        }

        $uid = htmlspecialchars($eventId, ENT_QUOTES | ENT_XML1);
        $body = '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><d:getetag /></d:prop>'
            .'<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT"><c:prop-filter name="UID">'
            .'<c:text-match collation="i;octet">'.$uid.'</c:text-match></c:prop-filter></c:comp-filter></c:comp-filter>'
            .'</c:filter></c:calendar-query>';

        $response = $client->withHeaders(['Depth' => '1'])
            ->withBody($body, 'application/xml')
            ->send('REPORT', $base);

        if (! $response->successful()
            || ! preg_match('~<([a-zA-Z0-9_.-]+:)?href\s*>([^<]+)</~', $response->body(), $matches)) {
            return null;
        }

        $href = trim($matches[2]);
        if ($href === '') {
            return null;
        }

        // サーバーはパスで返すので、CalDAV のアドレスと同じ場所のアドレスにする（ほかのホストへは送らない）
        $parts = parse_url($base);

        return str_starts_with($href, '/')
            ? $parts['scheme'].'://'.$parts['host'].(isset($parts['port']) ? ':'.$parts['port'] : '').$href
            : $href;
    }

    /**
     * CalDAV のアドレスが http(s) で、公開の IP アドレスだけを指すことを確かめる（SSRF の対策）。
     */
    private function assertSafeUrl(string $url): void
    {
        $scheme = strtolower((string) parse_url($url, PHP_URL_SCHEME));
        $host = (string) parse_url($url, PHP_URL_HOST);

        if (! in_array($scheme, ['http', 'https'], true) || $host === '') {
            throw new RuntimeException('The CalDAV URL is not allowed.');
        }

        $host = trim($host, '[]');
        $ips = filter_var($host, FILTER_VALIDATE_IP) ? [$host] : (gethostbynamel($host) ?: []);

        if ($ips === []) {
            throw new RuntimeException('The CalDAV host could not be resolved.');
        }

        foreach ($ips as $ip) {
            if (! filter_var($ip, FILTER_VALIDATE_IP, FILTER_FLAG_NO_PRIV_RANGE | FILTER_FLAG_NO_RES_RANGE)) {
                throw new RuntimeException('The CalDAV URL points to a non-public address.');
            }
        }
    }
}
