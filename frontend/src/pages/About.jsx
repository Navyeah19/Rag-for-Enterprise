import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { AnimatePresence, motion } from 'framer-motion';
import { ArrowLeft, ArrowRight, BookOpenCheck, FileSearch, GitCompareArrows, Quote, ShieldCheck, Sparkles, Workflow } from 'lucide-react';
import Header from '../components/Header';

const CAPABILITIES = [
  { icon: FileSearch, title: 'Evidence-grounded answers', body: 'Every answer is drawn from the documents and records indexed in your workspace, with the supporting source attached to the claim it supports.' },
  { icon: Workflow, title: 'Structured record lookups', body: 'Look up incidents, employee directory entries, and project allocations directly. Fields from different sources are joined only on identifiers those records actually share.' },
  { icon: GitCompareArrows, title: 'Change Impact Analyzer', body: 'Assess the downstream impact and risk of a proposed change before you act on it, with each finding tied back to the evidence behind it.' },
  { icon: ShieldCheck, title: 'Workspace control', body: 'Upload documents, connect sources, and manage the knowledge base from one place, with access governed by your signed-in role.' },
];

const STEPS = [
  { title: 'Ask', body: 'A question is classified and routed to the retrieval strategy it needs — document search, a structured record lookup, or both.', detail: 'Natural language questions are interpreted for intent and context, then sent to document retrieval, structured lookup, or both when the question needs evidence from multiple sources.' },
  { title: 'Retrieve', body: 'Semantic and keyword search find the relevant passages; structured retrieval reads the matching rows of the workspace tables.', detail: 'Dense semantic search and sparse keyword retrieval work together, followed by contextual reranking. Structured lookup reads matching rows from the workspace tables.' },
  { title: 'Verify', body: 'Identifiers are resolved exactly, related records are joined only when they share a verified key, and fields are attributed to the file that states them.', detail: 'The system checks identifiers and source attribution before combining records. Relationships without a shared, verified key are not inferred.' },
  { title: 'Answer', body: 'The answer is composed only from the verified evidence, with each field naming its own source.', detail: 'Responses stay grounded in retrieved evidence and include available citations and page or line references. If sources cannot support a response, Querya communicates uncertainty.' },
];

const cardTransformForOffset = (offset) => {
  if (offset === 0) {
    return {
      transform: 'translate3d(0px, 0px, 70px) rotateY(0deg) scale(1)',
      opacity: 1,
      zIndex: 30,
    };
  }
  if (offset === -1) {
    return {
      transform: 'translate3d(-62%, 8px, -110px) rotateY(28deg) scale(0.84)',
      opacity: 0.72,
      zIndex: 20,
    };
  }
  if (offset === 1) {
    return {
      transform: 'translate3d(62%, 8px, -110px) rotateY(-28deg) scale(0.84)',
      opacity: 0.72,
      zIndex: 20,
    };
  }
  if (offset < -1) {
    return {
      transform: 'translate3d(-108%, 18px, -230px) rotateY(38deg) scale(0.68)',
      opacity: 0.38,
      zIndex: 10,
    };
  }
  return {
    transform: 'translate3d(108%, 18px, -230px) rotateY(-38deg) scale(0.68)',
    opacity: 0.38,
    zIndex: 10,
  };
};

const circularOffset = (index, activeIndex, total) => {
  let diff = index - activeIndex;
  if (diff > total / 2) diff -= total;
  if (diff < -total / 2) diff += total;
  return diff;
};

const About = () => {
  const navigate = useNavigate();
  const [activeStep, setActiveStep] = useState(0);
  const [selectedCapability, setSelectedCapability] = useState(null);
  const [expandedStep, setExpandedStep] = useState(null);

  const moveToStep = (index) => {
    const next = (index + STEPS.length) % STEPS.length;
    if (next === activeStep) return;
    setExpandedStep(null);
    setActiveStep(next);
  };

  useEffect(() => {
    const roots = [document.documentElement, document.body, document.getElementById('root')].filter(Boolean);
    roots.forEach((element) => element.classList.add('document-scroll'));
    return () => roots.forEach((element) => element.classList.remove('document-scroll'));
  }, []);

  return (
    <div className="about-page-shell min-h-screen flex flex-col">
      <div aria-hidden="true" className="about-dot-field" />

      <div className="relative z-10 flex flex-col min-h-screen">
        <Header workspace="enterprise" onBack={() => navigate('/workspaces')} />

        <main className="max-w-7xl w-full mx-auto px-5 sm:px-8 lg:px-10 py-10 sm:py-14 space-y-16">
          <motion.section
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.42, ease: [0.22, 1, 0.36, 1] }}
            className="hero-glass relative overflow-hidden rounded-3xl p-8 sm:p-11 lg:p-14"
          >
            <div aria-hidden="true" className="about-3d-dot-accent" />
            <div className="grid items-center gap-10 lg:grid-cols-[1.2fr_0.8fr]">
              <div className="max-w-2xl">
                <div className="inline-flex items-center gap-2 rounded-full border border-white/15 bg-white/[0.06] px-3.5 py-1.5 mb-5">
                  <Sparkles className="w-4 h-4 text-glow" />
                  <span className="micro-label">Querya Enterprise</span>
                </div>
                <h1 className="text-[2rem] sm:text-4xl font-semibold tracking-tight text-white">About Querya</h1>
                <p className="mt-4 text-[0.9375rem] sm:text-base leading-relaxed text-secondary-text">
                  Querya is an AI-powered workspace to search, understand, and act on enterprise knowledge. It answers questions from your indexed documents and structured records, and shows the evidence behind each answer instead of asking you to take it on trust.
                </p>
                <motion.button
                  whileHover={{ scale: 1.02, y: -1 }}
                  whileTap={{ scale: 0.98 }}
                  onClick={() => navigate('/workspaces')}
                  className="gradient-btn mt-8 inline-flex items-center gap-2 rounded-xl px-6 py-3 text-[0.9375rem] font-semibold"
                >
                  Explore Workspace <ArrowRight className="w-4 h-4" />
                </motion.button>
              </div>
              <div className="glass-raised rounded-2xl p-6 sm:p-7">
                <p className="micro-label mb-4">From question to evidence</p>
                <div className="space-y-2.5">
                  {STEPS.map((step, index) => (
                    <button
                      key={step.title}
                      onClick={() => {
                        moveToStep(index);
                        document.getElementById('about-process')?.scrollIntoView({ behavior: 'smooth' });
                      }}
                      className={`flex w-full items-center gap-3.5 rounded-xl border px-3.5 py-3 text-left transition ${
                        activeStep === index
                          ? 'border-white/25 bg-white/[0.07]'
                          : 'border-transparent hover:border-white/15 hover:bg-white/[0.04]'
                      }`}
                    >
                      <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-white/15 bg-white/[0.04] text-[0.8125rem] font-medium text-white">
                        0{index + 1}
                      </span>
                      <span className="text-[0.9375rem] text-secondary-text">{step.title}</span>
                      <ArrowRight className="ml-auto h-4 w-4 text-muted" />
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </motion.section>

          <section className="space-y-6">
            <div className="flex items-end justify-between">
              <div>
                <p className="micro-label mb-2">A thoughtful way to work</p>
                <h2 className="text-[1.375rem] sm:text-2xl font-semibold tracking-tight text-white">What you can do</h2>
              </div>
              <BookOpenCheck className="hidden sm:block w-6 h-6 text-glow" />
            </div>
            <div className="about-capability-list" role="region" aria-label="Querya capabilities">
              <div className="about-capability-row">
                {CAPABILITIES.map(({ icon: Icon, title, body }, index) => {
                  const expanded = selectedCapability === index;
                  return (
                    <motion.button
                      key={title}
                      type="button"
                      aria-expanded={expanded}
                      onClick={() => setSelectedCapability((current) => (current === index ? null : index))}
                      whileTap={{ scale: 0.99 }}
                      className={`about-capability-card glass-card group rounded-2xl p-5 sm:p-6 text-left ${expanded ? 'is-expanded' : ''}`}
                    >
                      <div aria-hidden="true" className="about-3d-dot-accent" />
                      <div className="flex items-start justify-between">
                        <span className="about-capability-icon">
                          <Icon className="w-5 h-5" />
                        </span>
                        <span className="micro-label">0{index + 1}</span>
                      </div>
                      <h3>{title}</h3>
                      <p>{body}</p>
                    </motion.button>
                  );
                })}
              </div>
            </div>
          </section>

          <section id="about-process" className="space-y-6 scroll-mt-8">
            <div className="flex items-end justify-between">
              <div>
                <p className="micro-label mb-2">Clear at every stage</p>
                <h2 className="text-[1.375rem] sm:text-2xl font-semibold tracking-tight text-white">How an answer is grounded</h2>
              </div>
              <Quote className="hidden sm:block w-6 h-6 text-glow" />
            </div>

            <div className="about-slider" aria-roledescription="carousel" aria-label="Querya answer process">
              <div className="about-3d-stage">
                <div className="about-3d-track">
                  {STEPS.map((step, index) => {
                    const offset = circularOffset(index, activeStep, STEPS.length);
                    const isCenter = offset === 0;
                    const isExpanded = isCenter && expandedStep === index;
                    const pose = cardTransformForOffset(offset);

                    return (
                      <button
                        key={step.title}
                        type="button"
                        aria-expanded={isCenter ? isExpanded : undefined}
                        aria-controls={isCenter ? 'about-stage-details' : undefined}
                        aria-label={isCenter ? `${step.title} — ${isExpanded ? 'Click to collapse' : 'Click to expand'}` : `Show ${step.title}`}
                        onClick={() => {
                          if (isCenter) {
                            setExpandedStep((current) => (current === index ? null : index));
                          } else {
                            moveToStep(index);
                          }
                        }}
                        onKeyDown={(event) => {
                          if (event.key === 'ArrowRight') {
                            event.preventDefault();
                            moveToStep(activeStep + 1);
                          }
                          if (event.key === 'ArrowLeft') {
                            event.preventDefault();
                            moveToStep(activeStep - 1);
                          }
                        }}
                        style={pose}
                        className={`about-3d-card p-7 sm:p-8 text-left ${isCenter ? 'is-center' : ''} ${isExpanded ? 'is-expanded' : ''}`}
                      >
                        <div aria-hidden="true" className="about-3d-dot-accent" />
                        <div>
                          <div className="flex items-center justify-between gap-4">
                            <span className="flex h-12 w-12 items-center justify-center rounded-xl border border-white/20 bg-white/[0.08] text-[0.9375rem] font-semibold text-white">
                              0{index + 1}
                            </span>
                            {isCenter && (
                              <span className="micro-label">
                                {isExpanded ? 'Click to collapse' : 'Click to expand'}
                              </span>
                            )}
                          </div>

                          {isCenter ? (
                            <h3 className="mt-6 text-[1.5rem] sm:text-[1.75rem] font-semibold tracking-tight text-white">
                              {step.title}
                            </h3>
                          ) : (
                            <div className="mt-6 text-[1.375rem] font-semibold tracking-tight text-white/85">
                              {step.title}
                            </div>
                          )}

                          <p className="mt-3 text-[0.9375rem] sm:text-base leading-relaxed text-secondary-text">
                            {step.body}
                          </p>
                        </div>

                        <AnimatePresence initial={false}>
                          {isExpanded && (
                            <motion.div
                              id="about-stage-details"
                              initial={{ opacity: 0, height: 0, y: 6 }}
                              animate={{ opacity: 1, height: 'auto', y: 0 }}
                              exit={{ opacity: 0, height: 0, y: 4 }}
                              transition={{ duration: 0.28, ease: [0.22, 1, 0.36, 1] }}
                              className="overflow-hidden"
                            >
                              <p className="mt-5 border-t border-white/15 pt-4 text-[0.9375rem] leading-relaxed text-muted">
                                {step.detail}
                              </p>
                            </motion.div>
                          )}
                        </AnimatePresence>
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="about-slider-controls max-w-xl mx-auto">
                <button
                  type="button"
                  className="ghost-btn about-slider-arrow"
                  aria-label="Previous process card"
                  onClick={() => moveToStep(activeStep - 1)}
                >
                  <ArrowLeft />
                </button>
                <div className="about-slider-progress" aria-label={`Card ${activeStep + 1} of ${STEPS.length}`}>
                  {STEPS.map((step, index) => (
                    <button
                      key={step.title}
                      type="button"
                      aria-label={`Show ${step.title}`}
                      aria-current={activeStep === index ? 'step' : undefined}
                      onClick={() => moveToStep(index)}
                      className={activeStep === index ? 'is-active' : ''}
                    />
                  ))}
                </div>
                <span className="about-slider-count">
                  0{activeStep + 1} <span>/ 0{STEPS.length}</span>
                </span>
                <button
                  type="button"
                  className="ghost-btn about-slider-arrow"
                  aria-label="Next process card"
                  onClick={() => moveToStep(activeStep + 1)}
                >
                  <ArrowRight />
                </button>
              </div>
            </div>
          </section>
        </main>
      </div>
    </div>
  );
};

export default About;
