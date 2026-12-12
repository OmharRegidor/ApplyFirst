// Answer rule tests for lib/fill.js, using questions seen on the real forms (2026-12-12 study).
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
require("../lib/fill.js");
require("../lib/sites.js");
const { answer, kindOf, pickSalary, isSentText } = globalThis.AgadFill;
const { applyJobOf } = globalThis.AgadSites;
const MSG = "Hi, I'm Omhar.";
const YEARS = ["No experience", "Less than 1 year", "1 year", "2 years", "3 years", "More than 5 years"];

test("years questions: resume skills get the saved years, other skills 0, unknown left blank", () => {
  assert.equal(answer("How many years of work experience do you have with HTML?", "text"), "2");
  assert.equal(answer("How many years of work experience do you have with WordPress?", "text"), "0");
  assert.equal(answer("How many years of work experience do you have with Oxygen?", "text"), "0");
  assert.equal(answer("How many years of software development experience do you have? *", "text"), "2");
  assert.equal(answer("How many years' experience do you have as a web developer?", "choice", YEARS), "2 years");
  assert.equal(answer("How many years' experience do you have as a Web3 Developer?", "choice", YEARS), "No experience");
  assert.equal(answer("How many years of graphic design experience do you have?", "choice", YEARS), "No experience");
  assert.equal(answer("How many years of experience do you have with digital marketing tools?", "text"), null);
  assert.equal(answer("How many years with React?", "text", null, null, { years: 4 }), "4");
});

test("salary, degree, on-site and remote", () => {
  const pay = ["₱50K", "₱55K", "₱60K", "₱70K", "₱150K or more"];
  assert.equal(answer("What's your expected monthly basic salary?", "choice", pay), "₱55K");
  assert.equal(answer("What's your expected monthly basic salary?", "choice", ["₱50K", "₱60K", "₱70K"]), "₱50K");
  assert.equal(answer("Expected salary", "text"), "55000");
  assert.equal(answer("Expected salary", "text", null, null, { salaryMin: 70000, salaryMax: 90000 }), "80000");
  assert.equal(pickSalary(["PHP 40,000", "PHP 65,000"], 60000), "PHP 65,000");
  assert.equal(answer("Which of the following types of qualifications do you have?", "choice",
    ["High School Diploma", "Diploma", "Bachelor Degree", "Master Degree"]), "Bachelor Degree");
  assert.equal(answer("Are you open to reporting face-to-face once or twice a week?", "choice", ["Yes", "No"]), "No");
  assert.equal(answer("Are you comfortable working remotely?", "choice", ["Yes", "No"]), "Yes");
  assert.equal(answer("Are you open to reporting face-to-face once or twice a week?", "textarea"), null);
});

test("checkbox lists tick only skills on the resume", () => {
  assert.deepEqual(answer("Which of the following programming languages are you experienced in?", "multi",
    ["HTML", "CSS", "JavaScript", "Java", "Python", "PHP", "None of these"]), ["HTML", "CSS", "JavaScript"]);
  assert.deepEqual(answer("Which of the following front end development libraries and frameworks are you proficient in?", "multi",
    ["jQuery", "Bootstrap", "Angular.js", "React.js", "Node.js"]), ["React.js", "Node.js"]);
  assert.equal(answer("Which of the following do you have?", "multi", ["Car", "Bike"]), null);
});

test("cover letter gets the message, other free text is left for the owner", () => {
  assert.equal(kindOf("Write a cover letter"), "cover");
  assert.equal(answer("Write a cover letter", "textarea", null, MSG), MSG);
  assert.equal(answer("Write a cover letter", "textarea", null, null), null);
  assert.equal(answer("Do you have experience with front-end frameworks (e.g., React, Angular)?", "textarea", null, MSG), null);
  assert.equal(answer("Mobile phone number", "text"), null);
});

test("sent screens and apply page job ids", () => {
  assert.ok(isSentText("Your application was sent to MultiplyMii!"));
  assert.ok(isSentText("Your application has been submitted"));
  assert.ok(!isSentText("Apply to MultiplyMii"));
  assert.deepEqual(applyJobOf("https://ph.jobstreet.com/job/96414642/apply/role-requirements"), { site: "jobstreet", id: "96414642" });
  assert.deepEqual(applyJobOf("https://www.linkedin.com/jobs/view/4491108727/"), { site: "linkedin", id: "4491108727" });
  assert.equal(applyJobOf("https://smartapply.indeed.com/beta/indeedapply/form/x"), null);
  assert.equal(applyJobOf("https://ph.jobstreet.com.evil.com/job/1234/apply"), null);
});
