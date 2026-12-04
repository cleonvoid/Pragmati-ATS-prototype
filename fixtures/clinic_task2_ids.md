# Clinic task 2: hand an accepted offer over to PeopleCore

One row of the table below is yours. Everything here is fake. Do these steps in order:

1. Open your candidate (Pool, search the name) and use **Record accepted offer** with the typo ID from your row.
   Pick any branch and any start date. The ID is rejected at once, with a reason.
2. Open the PeopleCore simulator (http://localhost:8001/sim/peoplecore) and turn the payroll lock on (press **on**).
3. Back on the candidate, fix the ID: type the valid ID from your row into the form that is shown again, and record the offer.
4. Look at the Hires page: your hire is validated, then held (waiting for the payroll lock to lift).
5. In the simulator, turn the payroll lock off (press **off**). Within a few seconds your hire is sent.

At the end the Hires page has one row for your candidate, and the event console shows the same hire through every state.

| # | Candidate | Valid ID | Typo |
| --- | --- | --- | --- |
| 1 | Bùi Hải Phong | `999705132188` | `99970532188` |
| 2 | Nguyễn Minh Khánh | `999528505195` | `99952505195` |
| 3 | Lý Minh Sơn | `999690788630` | `99969078630` |
| 4 | Trần Gia Huy | `999427093104` | `99942793104` |
| 5 | Lý Văn Mai | `999639832010` | `99963983200` |
