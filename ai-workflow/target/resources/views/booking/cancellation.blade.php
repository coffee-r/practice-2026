<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Appointment Cancelled</title>
    @if ($companyColor)
        <style>:root { --company-color: {{ $companyColor }}; }</style>
    @endif
</head>
<body>
<div id="message-frame" class="text-center">
    <h3>Appointment Cancelled</h3>
    <p>Your appointment has been successfully cancelled.</p>
    <a href="{{ url('/') }}">Go To Booking Page</a>
</div>
@include('booking.analytics')
</body>
</html>
