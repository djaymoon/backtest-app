//+------------------------------------------------------------------+
//|  export_calendar.mq5                                             |
//|  MT5 economic calendar -> data/macro/raw/mt5_calendar_export.tsv |
//+------------------------------------------------------------------+
//
// Stage ONE of the macro pipeline, and the only stage that cannot run from
// Python: the calendar lives inside the terminal. Run this once inside MT5,
// drop the TSV in data/macro/raw/, then:
//
//     python -m btlab.macro.importer --replace
//     python -m btlab.macro.verify
//
// WHY THIS FILE IS IN THE REPO
// It was not, for a long time, and that cost real data. The first version of
// this export wrote only the release instant, so a figure's REFERENCE PERIOD
// was unavailable downstream and btlab/macro/providers/mt5_calendar.py had to
// assume `event_ts == release_ts`. That assumption is false whenever an agency
// publishes two reference periods at the same moment — the BEA released
// February AND March 2019 PCE together at 2019-04-29 12:30 after the shutdown,
// and Japan's MOF routinely publishes two holiday weeks at once. Those rows
// then collided on the importer's dedup key and one was silently destroyed
// (94 rows in the 2026-08 export). Fixing it required changing this script,
// which did not exist anywhere under version control.
//
// THE COLUMN THAT MATTERS IS `period`
// MqlCalendarValue.period is the start of the interval the figure describes.
// It maps to event_ts_utc; `time` maps to release_ts_utc. Together they give
// the calendar the same two-timestamp honesty the COT provider already has,
// and they make the two simultaneously-published periods distinguishable
// without touching the dedup key.
//
// TIMES ARE TRADE SERVER TIME, not UTC. The importer converts using
// config/macro.yaml: broker_timezone. Do not convert here — one bridge, in one
// place (invariant 7).
//
// VALUES are stored as long, scaled by 1,000,000, with LONG_MIN meaning "no
// value". An absent value is written as an EMPTY FIELD, never as 0: a 0 is a
// real economic reading and the two must not be confused.

#property script_show_inputs
#property strict

input string InpFileName = "mt5_calendar_export.tsv";
input datetime InpFrom   = D'2014.01.01 00:00';
input datetime InpTo     = D'2027.01.01 00:00';

// MqlCalendarValue stores values scaled by this factor.
#define CAL_VALUE_DIVISOR 1000000.0

//+------------------------------------------------------------------+
//| A value that was never published is empty, never zero.           |
//+------------------------------------------------------------------+
string ValueField(const long raw)
  {
   if(raw == LONG_MIN)
      return("");
   return(DoubleToString(raw / CAL_VALUE_DIVISOR, 6));
  }

//+------------------------------------------------------------------+
//| Canonical spellings — the importer normalizes these, but keeping |
//| them stable here means it never has to guess at a build's locale.|
//+------------------------------------------------------------------+
string ImportanceName(const ENUM_CALENDAR_EVENT_IMPORTANCE importance)
  {
   switch(importance)
     {
      case CALENDAR_IMPORTANCE_LOW:      return("low");
      case CALENDAR_IMPORTANCE_MODERATE: return("medium");
      case CALENDAR_IMPORTANCE_HIGH:     return("high");
      default:                           return("none");
     }
  }

//+------------------------------------------------------------------+
//| Whether the published release TIME can be trusted. A floating or |
//| tentative event has no fixed clock, so release_ts_utc for it is  |
//| an estimate — the importer records this so a news-blackout rule  |
//| can decline to trust one.                                        |
//+------------------------------------------------------------------+
string TimeModeName(const ENUM_CALENDAR_EVENT_TIMEMODE mode)
  {
   switch(mode)
     {
      case CALENDAR_TIMEMODE_DATETIME:  return("exact");
      case CALENDAR_TIMEMODE_DATE:      return("date_only");
      case CALENDAR_TIMEMODE_NOTIME:    return("no_time");
      case CALENDAR_TIMEMODE_TENTATIVE: return("tentative");
      default:                          return("unknown");
     }
  }

string Stamp(const datetime t)
  {
   if(t == 0)
      return("");
   return(TimeToString(t, TIME_DATE | TIME_SECONDS));
  }

//+------------------------------------------------------------------+
void OnStart()
  {
   int handle = FileOpen(InpFileName, FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON);
   if(handle == INVALID_HANDLE)
     {
      // FILE_COMMON writes to the shared terminal folder; without it the file
      // lands in a per-instance sandbox that is awkward to find.
      PrintFormat("export_calendar: cannot open %s (error %d)", InpFileName, GetLastError());
      return;
     }

   // The header is a CONTRACT with btlab/macro/providers/mt5_calendar.py.
   // server_time/currency/country/importance/actual/forecast/previous/event_name
   // are the original eight and must keep their names — the provider still
   // accepts an export without the newer columns, so an old TSV keeps working.
   FileWrite(handle,
             "server_time\tperiod\tcurrency\tcountry\timportance\tactual\tforecast\t"
             "previous\trevised_previous\trevision\ttime_mode\tevent_id\tvalue_id\tevent_name");

   MqlCalendarCountry countries[];
   int n_countries = CalendarCountries(countries);
   if(n_countries <= 0)
     {
      Print("export_calendar: CalendarCountries() returned nothing — is the "
            "terminal connected and the calendar enabled?");
      FileClose(handle);
      return;
     }

   long written = 0, skipped_no_event = 0;

   for(int c = 0; c < n_countries; c++)
     {
      MqlCalendarValue values[];
      int n_values = CalendarValueHistory(values, InpFrom, InpTo, countries[c].code);
      if(n_values <= 0)
         continue;

      for(int v = 0; v < n_values; v++)
        {
         MqlCalendarEvent event;
         if(!CalendarEventById(values[v].event_id, event))
           {
            // A value whose event definition is missing has no name, currency
            // or importance — nothing downstream could key on it. Counted and
            // reported rather than dropped in silence.
            skipped_no_event++;
            continue;
           }

         FileWrite(handle,
                   Stamp(values[v].time) + "\t" +
                   Stamp(values[v].period) + "\t" +
                   countries[c].currency + "\t" +
                   countries[c].code + "\t" +
                   ImportanceName(event.importance) + "\t" +
                   ValueField(values[v].actual_value) + "\t" +
                   ValueField(values[v].forecast_value) + "\t" +
                   ValueField(values[v].prev_value) + "\t" +
                   ValueField(values[v].revised_prev_value) + "\t" +
                   IntegerToString(values[v].revision) + "\t" +
                   TimeModeName(event.time_mode) + "\t" +
                   IntegerToString((long)values[v].event_id) + "\t" +
                   IntegerToString((long)values[v].id) + "\t" +
                   event.name);
         written++;
        }
     }

   FileClose(handle);
   PrintFormat("export_calendar: wrote %I64d rows to %s (%d countries, %I64d values "
               "skipped for a missing event definition)",
               written, InpFileName, n_countries, skipped_no_event);
   PrintFormat("export_calendar: copy it to data/macro/raw/ then run "
               "`python -m btlab.macro.importer --replace`");
  }
//+------------------------------------------------------------------+
