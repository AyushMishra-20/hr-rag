import json
L,P,A,W,C="leave_policy","promotion_policy","attendance_policy","wfh_policy","code_of_conduct"
rows=[
("How many casual leaves do full-time employees get in a year?","12 days.",L,2),
("When do I need a medical certificate for sick leave?","When sick leave is more than 2 consecutive days.",L,2),
("How many earned leave days can I carry forward?","Up to 30 days.",L,3),
("Can I take earned leave during probation?","No. Earned leave starts only after confirmation.",L,4),
("How long is paternity leave and by when must I use it?","10 working days, within 6 months of the child's birth.",L,5),
("How much leave does an intern get?","1 paid day per completed month.",L,6),
("What rating and tenure do I need to be promoted?","At least 18 months in grade and a rating of 4 or higher out of 5.",P,2),
("How long must a G5 employee wait before promotion to G6?","At least 30 months, plus leadership panel approval.",P,3),
("When are promotion results announced?","1 April.",P,1),
("How can I appeal if I am not promoted?","In writing to the HR Head within 15 days of the announcement.",P,6),
("What happens if I come late three times in a month?","Half a day of casual leave is deducted.",A,3),
("I forgot to check out yesterday. How long do I have to fix it?","3 working days, with manager approval.",A,4),
("How many days a week can I work from home?","Up to 2 days for eligible employees.",W,2),
("Can a new joiner on probation work from home?","Only with written approval from the department head.",W,1),
("Can I accept a gift worth INR 5,000 from a vendor?","No. Above INR 2,000 it must be declined or declared to HR.",C,3),
("Can I do freelance work on weekends?","Only if declared to HR and approved in writing before it starts.",C,5),
("What is the notice period if I resign?",None,None,None),
("Does the company reimburse my home internet bill?",None,None,None),
("How many days of bereavement leave do I get?",None,None,None),
("What is the health insurance coverage amount?",None,None,None),
]
out=[{"id":i,"question":q,"answerable":a is not None,
      "expected_answer":a or "Not covered in the policies. Contact HR.",
      "source":f"{d}#{s}" if d else None} for i,(q,a,d,s) in enumerate(rows,1)]
json.dump(out,open("eval/questions.json","w"),indent=2)
print(len(out),"questions")
