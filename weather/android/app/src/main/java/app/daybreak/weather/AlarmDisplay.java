package app.daybreak.weather;

import java.time.Instant;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

final class AlarmDisplay {
    private static final Pattern TIME = Pattern.compile(
            "(?i)(?<![0-9:])([01]?[0-9]|2[0-3]):([0-5][0-9])(?![0-9:])(?:[\\s\\p{Zs}]*(AM|PM)\\b)?");

    // Some clocks publish an advance event to AlarmManager but the ringing time
    // to NEXT_ALARM_FORMATTED. The latter is only a label, not a dated instant.
    static long resolve(long trigger, String label, ZoneId zone) {
        if (label == null) return trigger;
        Matcher match = TIME.matcher(label);
        if (!match.find()) return trigger;
        int hour = Integer.parseInt(match.group(1));
        int minute = Integer.parseInt(match.group(2));
        String period = match.group(3);
        if (match.find()) return trigger;
        if (period != null) {
            if (hour < 1 || hour > 12) return trigger;
            hour = hour % 12 + (period.equalsIgnoreCase("PM") ? 12 : 0);
        }
        ZonedDateTime event = Instant.ofEpochMilli(trigger).atZone(zone);
        int delta = Math.floorMod(hour * 60 + minute - event.getHour() * 60 - event.getMinute(), 1440);
        if (delta == 0 || delta > 60) return trigger;
        ZonedDateTime candidate = event.plusMinutes(delta);
        if (candidate.getHour() != hour || candidate.getMinute() != minute) return trigger;
        return candidate.toInstant().toEpochMilli();
    }
}
