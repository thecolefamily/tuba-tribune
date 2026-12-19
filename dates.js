/* The Tuba Tribune — important dates.
   Add a new date by copying a line and changing it.
     name:  who it's for          what:  birthday, anniversary, gotcha day, etc.
     who:   a short description   m / d: month and day      y: year (optional, for "turns 5" or "2nd anniversary")
     kind:  "person", "wife", "self", "pet" or "us"
     call:  true if Frank should call them      gift: true if he usually gets them a gift
   Reminders start 3 weeks ahead for people and anniversaries, and 1 week ahead for pets. */
var TRIB = window.TRIB = window.TRIB || {};
TRIB.dates = [
  {name: "Frank",        what: "birthday",               kind: "self",   m: 8,  d: 29},
  {name: "Jenna",        what: "birthday",               kind: "wife",   m: 5,  d: 4,  gift: true},
  {name: "Gail",         what: "birthday", who: "Gail Cole, Jenna's mom", kind: "person", m: 12, d: 18, call: true, gift: true},
  {name: "Tucker",       what: "birthday", who: "Tucker Cole, Jenna's dad", kind: "person", m: 6,  d: 8,  call: true, gift: true},
  {name: "Rob",          what: "birthday", who: "Rob Barbaro, your brother", kind: "person", m: 12, d: 6,  call: true, gift: true},
  {name: "Duncan",       what: "birthday", who: "our cat",     kind: "pet",    m: 6,  d: 10},
  {name: "Duck & Goose", what: "birthday", who: "our orange cats", kind: "pet", m: 2, d: 22},
  {name: "Ringo",        what: "birthday", who: "our dog",     kind: "pet",    m: 11, d: 22},
  {name: "Houdini",      what: "gotcha day", who: "our bunny", kind: "pet",    m: 2,  d: 2},
  {name: "Frank & Jenna", what: "wedding anniversary",    kind: "us", m: 6,  d: 15, y: 2024},
  {name: "Frank & Jenna", what: "engagement anniversary", kind: "us", m: 10, d: 30, y: 2022}
];

/* Drill weekends (optional). The page also finds drills on Frank's Google Calendar automatically
   once it's connected, and he can type the next drill date right on the page.
   Format: {start: "YYYY-MM-DD", end: "YYYY-MM-DD"} */
TRIB.drills = [
  // {start: "2027-01-09", end: "2027-01-10"},
];
