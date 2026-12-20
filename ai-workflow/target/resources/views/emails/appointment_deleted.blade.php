<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <title>Appointment Cancelled | {{ $settings['company_name'] }}</title>
</head>
<body style="font: 13px arial, helvetica, tahoma;">
<div style="width: 650px; border: 1px solid #eee; margin: 30px auto;">
    <div style="height: 45px; padding: 10px 15px; background-color: {{ $settings['company_color'] ?? '#429a82' }};">
        <strong style="color: #fff; font-size: 18px;">{{ $settings['company_name'] }}</strong>
    </div>

    <div style="padding: 10px 15px;">
        <h2>Appointment Cancelled</h2>
        <p>The following appointment was removed from the company's schedule.</p>

        <h2>Appointment Details</h2>
        <table>
            <tr><td style="padding: 3px; font-weight: bold;">Service</td><td style="padding: 3px;">{{ $service->name }}</td></tr>
            <tr><td style="padding: 3px; font-weight: bold;">Provider</td><td style="padding: 3px;">{{ trim($provider->first_name.' '.$provider->last_name) }}</td></tr>
            <tr><td style="padding: 3px; font-weight: bold;">Start</td><td style="padding: 3px;">{{ $start }}</td></tr>
            <tr><td style="padding: 3px; font-weight: bold;">End</td><td style="padding: 3px;">{{ $end }}</td></tr>
            <tr><td style="padding: 3px; font-weight: bold;">Timezone</td><td style="padding: 3px;">{{ $timezone ?: $provider->timezone }}</td></tr>
        </table>

        <h2>Customer Details</h2>
        <table>
            <tr><td style="padding: 3px; font-weight: bold;">Name</td><td style="padding: 3px;">{{ trim($customer->first_name.' '.$customer->last_name) }}</td></tr>
            <tr><td style="padding: 3px; font-weight: bold;">Email</td><td style="padding: 3px;">{{ $customer->email }}</td></tr>
            <tr><td style="padding: 3px; font-weight: bold;">Phone Number</td><td style="padding: 3px;">{{ $customer->phone_number }}</td></tr>
        </table>

        <h2>Reason</h2>
        <p>{{ $reason }}</p>
    </div>

    <div style="padding: 10px; text-align: center; margin-top: 10px; border-top: 1px solid #eee; background: #fafafa;">
        Powered by <a href="https://easyappointments.org" style="text-decoration: none;">Easy!Appointments</a>
        | <a href="{{ $settings['company_link'] }}" style="text-decoration: none;">{{ $settings['company_name'] }}</a>
    </div>
</div>
</body>
</html>
