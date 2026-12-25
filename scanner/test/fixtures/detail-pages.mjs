// Detail pages of public job postings (fetched 2026-12-25 with the scanner's own user agent, robots.txt allowing), cut down
// to the markup that decides where the text is plus the first sentences of the public job text. No personal data.

const NAV = "<header><nav><ul><li><a href=\"/\">Home</a></li><li><a href=\"/search\">Search by Keyword</a></li><li>View profile</li><li>Employee Login</li></ul></nav></header>";

/** SAP SuccessFactors career site: microdata region full of nested spans, no JSON-LD. */
export const SUCCESSFACTORS = `<html lang="en-GB"><head><title>Applied Scientist Job Details | G42</title><meta property="og:title" content="Applied Scientist" /></head><body>${NAV}
<p id="job-location" class="jobLocation "><strong>Location:</strong> <span class="jobGeoLocation">Abu Dhabi, Abu Dhabi, AE </span></p><style type="text/css">#job-location.job-location-inline { display: inline; }</style>
<div class="job"> <span itemprop="description" class="jobdescription"><p><span style="font-family:default;font-size:10.0pt">Inception42, a G42 company, is the region's leading innovator of AI-powered domain-specific as well as industry-agnostic products, built on a rich heritage of research and development. </span></p><div><div style="font-size:14.0px;word-wrap:break-word"><H2 style="font-size:1.0em;margin:0.0px"><b>Overview:</b></H2> </div><div><p>Inception is seeking a highly proficient and accomplished Applied Scientist, with a proven track record, to develop efficient deep-learning and generative AI algorithms and conceive innovative AI-centric models.</p><p><strong>The opportunity</strong></p><p>Join a fast-paced, future-driven company and become part of a dynamic, forward-thinking team.</p></div></div></span></div>
<footer>Careers Home <span>View All Jobs</span></footer></body></html>`;

/** SmartRecruiters: the microdata region holds one section per heading. */
export const SMARTRECRUITERS = `<html><head><meta property="og:title" content="Regional Partnerships Manager"><meta property="og:site_name" content="Delivery Hero"></head><body>${NAV}
<div class="job-sections"><div itemprop="description"><section class="job-section" id="st-companyDescription"><div><h2 class="title">Company Description</h2></div><div class="wysiwyg spl-wysiwyg"><p>At TabSquare, we believe dining is more than food. Our mission is to reimagine the way people dine and restaurants grow.</p></div></section><section class="job-section" id="st-jobDescription"><div><h2 class="title">Job Description</h2></div><div class="wysiwyg spl-wysiwyg" itemprop="responsibilities"><p>Role Overview:</p><p>As a Partnerships Manager at TabSquare, you will spearhead the development and nurturing of TabSquare's partnerships.</p></div></section><section><h2 class="title">Qualifications</h2><div itemprop="qualifications"><ul><li><p>Bachelor's degree in Business, Information Technology, or a related field.</p></li></ul></div></section></div></div><div>Share this job</div></body></html>`;

/** A recruiter's own site (html-list source): nothing marks the description, only the page itself. */
export const PLAIN_PAGE = `<html><head><title>Azure Machine Learning Engineer - Financial Services - Kingston Stanley Recruitment</title></head><body>
<header><div class="logo"><h1><a href="/">Kingston Stanley digital, marketing, tech and support function recruitment</a></h1></div><nav><ul><li><a href="/jobs/">Jobs</a></li><li><a href="/contact/">Contact</a></li></ul></nav></header>
<section class='content'><h1 class="wp-block-heading job-detail-heading">Azure Machine Learning Engineer &#8211; Financial Services</h1><h2>LOCATION</h2><p>United Arab Emirates</p><h2>EMPLOYMENT TYPE</h2><p>Permanent</p>
<div class="job-desc"><p><strong>Job Type:</strong> Permanent, Full-time</p><h3>About the Opportunity</h3><p>Kingston Stanley is recruiting an Azure Machine Learning Engineer on behalf of an established organisation based in Dubai.</p><p>This is an excellent opportunity for a technically capable Machine Learning Engineer or MLOps professional to join an established Data function, taking ownership of production machine learning systems.</p></div></section></body></html>`;

/** Volcanic job board (html-list source): complete JSON-LD with an unquoted type attribute. */
export const JSONLD_PAGE = `<html><head><title>Senior AI Engineer</title><script type=application/ld+json>{"@context":"http://schema.org/","@type":"JobPosting","title":"Senior AI Engineer","hiringOrganization":{"@type":"Organization","name":"Discovered"},"description":"\\u003cp\\u003e\\u003cb\\u003e\\u003cspan\\u003eDiscover the Opportunity\\u003c/span\\u003e\\u003c/b\\u003e\\u003cbr\\u003e\\u003cspan\\u003eWe're partnering with an innovative technology organisation that is investing heavily in AI to build next-generation software solutions for enterprise customers.\\u003c/span\\u003e\\u003cbr\\u003e\\u003cspan\\u003eAs the business continues to expand its AI capability, they're looking for a Senior AI Engineer to design, develop, and deploy production-ready AI solutions that solve complex business challenges.\\u003c/span\\u003e\\u003c/p\\u003e"}</script></head><body>${NAV}</body></html>`;

/** Oracle Recruiting Cloud: the page is an empty shell, the public REST resource has the text in parts. */
export const ORACLE_URL = "https://fa-evmr-saasfaprod1.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/39099";
export const ORACLE_API = "https://fa-evmr-saasfaprod1.fa.ocs.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails?expand=all&onlyData=true&finder=ById;Id=%2239099%22,siteNumber=CX_1";
export const ORACLE_JSON = JSON.stringify({ items: [{
  Id: "39099", Title: "Senior Software Development Engineer", PrimaryLocation: "India", ExternalContactName: null, ExternalContactEmail: null,
  ExternalDescriptionStr: "<p>As a &nbsp;Software Development Engineer, you will play a crucial role in our team's success. Your expertise will shape scalable, secure, high-performance software.</p>",
  ExternalResponsibilitiesStr: "<ul style=\"-webkit-text-stroke-width: 0px;\"><li>Design and develop scalable services for the optical networks product line.</li></ul>",
  ExternalQualificationsStr: "<ul><li><span style=\"background-color: rgb(255, 255, 255);\">Bachelor's degree and several years of experience in software development.</span></li></ul>",
  CorporateDescriptionStr: "<div>\n <b>Advancing connectivity to secure a brighter world.</b>\n</div>",
}] });

/** Greenhouse job board API: entity-encoded HTML. */
export const GREENHOUSE_URL = "https://job-boards.greenhouse.io/okx/jobs/8233972003";
export const GREENHOUSE_API = "https://boards-api.greenhouse.io/v1/boards/okx/jobs/8233972003";
export const GREENHOUSE_JSON = JSON.stringify({
  id: 8233972003, title: "Customer Experience Specialist, Comprehensive Service (Mandarin Speaking)", company_name: "OKX", location: { name: "Kuala Lumpur, Malaysia" },
  content: "&lt;p class=&quot;p1&quot;&gt;&lt;strong&gt;Who We Are&lt;/strong&gt;&lt;/p&gt;\n&lt;p class=&quot;p1&quot;&gt;At OKX, we believe that the future will be reshaped by crypto, and ultimately contribute to every individual&#39;s freedom.&lt;/p&gt;",
});
