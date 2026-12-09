//+------------------------------------------------------------------+
//| ExportCalendar.mq5                                                |
//| Script for MetaTrader 5: writes the economic calendar of a date   |
//| range into MQL5/Files/calendar_export.csv in the format Tick      |
//| Replay reads (times in UTC).                                      |
//| Copy the file to data/calendar/calendar.csv afterwards.           |
//+------------------------------------------------------------------+
#property script_show_inputs
#property strict

input datetime InpFrom = D'2024.01.01';   // first day
input datetime InpTo   = D'2026.12.31';   // last day
input bool     InpServerIsNyPlus7 = true; // server time = New York + 7 h

string Importance(const ENUM_CALENDAR_EVENT_IMPORTANCE imp)
  {
   switch(imp)
     {
      case CALENDAR_IMPORTANCE_HIGH:     return "HIGH";
      case CALENDAR_IMPORTANCE_MODERATE: return "MODERATE";
      case CALENDAR_IMPORTANCE_LOW:      return "LOW";
     }
   return "NONE";
  }

// New York UTC offset in hours (-4 summer, -5 winter): second Sunday of March to first Sunday of November
int NyOffset(const datetime ny)
  {
   MqlDateTime d;
   TimeToStruct(ny, d);
   if(d.mon < 3 || d.mon > 11) return -5;
   if(d.mon > 3 && d.mon < 11) return -4;
   int firstSun = 1 + (7 - (d.day_of_week - (d.day - 1) % 7 + 7) % 7) % 7;   // day of month of the first Sunday
   if(d.mon == 3) return (d.day > firstSun + 7 || (d.day == firstSun + 7 && d.hour >= 2)) ? -4 : -5;
   return (d.day > firstSun || (d.day == firstSun && d.hour >= 2)) ? -5 : -4;
  }

string Value(const long v)
  {
   return v == LONG_MIN ? "" : DoubleToString(v / 1000000.0, 3);
  }

void OnStart()
  {
   MqlCalendarValue values[];
   if(CalendarValueHistory(values, InpFrom, InpTo) <= 0)
     {
      Print("no calendar values: ", GetLastError());
      return;
     }
   int h = FileOpen("calendar_export.csv", FILE_WRITE | FILE_ANSI | FILE_TXT);
   if(h == INVALID_HANDLE)
     {
      Print("cannot write file: ", GetLastError());
      return;
     }
   FileWriteString(h, "time;country;currency;event;importance;actual;forecast;previous\n");
   // calendar times are trade server time. Most brokers run New York time + 7 h (UTC+2 winter, UTC+3 summer);
   // set InpServerIsNyPlus7 = false if yours uses a fixed offset, then the current offset is used for all rows
   int n = 0;
   for(int i = 0; i < ArraySize(values); i++)
     {
      MqlCalendarEvent ev;
      MqlCalendarCountry co;
      if(!CalendarEventById(values[i].event_id, ev) || !CalendarCountryById(ev.country_id, co))
         continue;
      datetime ny = values[i].time - 7 * 3600;
      datetime utc = InpServerIsNyPlus7 ? (datetime)(ny - NyOffset(ny) * 3600)
                                        : (datetime)((long)values[i].time - (long)(TimeTradeServer() - TimeGMT()));
      FileWriteString(h, StringFormat("%s;%s;%s;%s;%s;%s;%s;%s\n", TimeToString(utc, TIME_DATE | TIME_MINUTES),
                      co.code, co.currency, ev.name, Importance(ev.importance), Value(values[i].actual_value),
                      Value(values[i].forecast_value), Value(values[i].prev_value)));
      n++;
     }
   FileClose(h);
   PrintFormat("%d calendar rows written to MQL5/Files/calendar_export.csv", n);
  }
//+------------------------------------------------------------------+
