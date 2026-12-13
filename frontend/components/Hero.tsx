
'use client';

import { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { GitBranch, Zap, Database } from 'lucide-react';

const fadeUp = {
  hidden: { opacity: 0, y: 24 },
  visible: (i: number) => ({
    opacity: 1,
    y: 0,
    transition: { delay: i * 0.12, duration: 0.5, ease: 'easeOut' },
  }),
};

const stats = [
  { value: '12', label: 'languages supported' },
  { value: 'Neo4j', label: 'powered graph DB' },
];

const steps = [
  {
    icon: <GitBranch size={20} className="text-[#00d4a0]" />,
    label: 'COMPLETED',
    title: 'Implemented',
    items: [
      'Neo4j graph with sample COBOL estate (32 nodes)',
      'FastAPI: graph, search, impact, ask and explain',
      'Cytoscape UI: levels, filters and impact ripple',
      'Safe Text-to-Cypher with fallback',
    ],
  },
  {
    icon: <Zap size={20} className="text-[#38bdf8]" />,
    label: 'IN PROGRESS',
    title: 'Development',
    items: [
      'COBOL parser (ProLeap) for .cbl files',
      'Testing on larger graphs',
      'Demo hardening and screenshots',
    ],
  },
  {
    icon: <Database size={20} className="text-[#a78bfa]" />,
    label: 'SYSTEM ARCHITECTURE',
    title: 'Technology Stack',
    items: [
      'Browser UI: HTML + Cytoscape.js',
      'FastAPI: search, impact, ask and explain',
      'Claude AI: Text-to-Cypher + fallback',
      'Neo4j 5: COBOL knowledge graph',
    ],
  },
];

export default function Hero() {
  const [repoCount, setRepoCount] = useState<number>(0);

  useEffect(() => {
    const fetchRepoCount = async () => {
      try {
        const response = await fetch(
          'http://127.0.0.1:8000/api/stats/repos',
          { cache: 'no-store' }
        );

        if (!response.ok) {
          throw new Error('Failed to fetch repository count');
        }

        const data = await response.json();
        setRepoCount(data.total);
      } catch (error) {
        console.error('Repository counter error:', error);
      }
    };

    fetchRepoCount();

    const interval = setInterval(fetchRepoCount, 10000);

    return () => clearInterval(interval);
  }, []);

  return (
    <section className="relative flex flex-col items-center justify-center text-center pt-28 pb-16 px-4">

      {/* Background grid */}
      <div className="absolute inset-0 bg-grid opacity-30 pointer-events-none" />
      <div className="absolute inset-0 bg-dots pointer-events-none" />

      {/* Radial gradient glow */}
      <div
        className="absolute inset-0 pointer-events-none"
        style={{
          background:
            'radial-gradient(ellipse 60% 50% at 50% 0%, rgba(91,77,255,0.15) 0%, transparent 70%)',
        }}
      />

      <div className="relative z-10 max-w-4xl mx-auto">

        {/* Hackathon badge */}
        <motion.div
          custom={0}
          initial="hidden"
          animate="visible"
          variants={fadeUp}
          className="inline-flex items-center gap-2 px-3 py-1 rounded-full border border-[#2a2a3a] bg-[#111118] text-xs text-[#8888aa] mb-8 font-mono"
        >
          <span className="w-2 h-2 rounded-full bg-[#00d4a0] animate-pulse" />
          Code Is Written in Lines. Intelligence Lives Between Them.
        </motion.div>

        {/* Headline */}
        <motion.h1
          custom={1}
          initial="hidden"
          animate="visible"
          variants={fadeUp}
          className="text-5xl md:text-7xl font-bold tracking-tight leading-[1.08] mb-6"
          style={{ fontFamily: 'var(--font-display)' }}
        >
          Decode Any
          <br />
          <span
            className="bg-clip-text text-transparent"
            style={{
              backgroundImage:
                'linear-gradient(135deg, #5b4dff 0%, #38bdf8 50%, #00d4a0 100%)',
            }}
          >
            Codebase
          </span>{' '}
          in Seconds.
        </motion.h1>

        {/* Subtitle */}
        <motion.p
          custom={2}
          initial="hidden"
          animate="visible"
          variants={fadeUp}
          className="text-lg md:text-xl text-[#8888aa] max-w-2xl mx-auto mb-4 leading-relaxed"
        >
          One Change Can Ripple Through an Entire System. Now, See It Beforehand,
          and AI answers — powered by{' '}
          <span className="text-[#00d4a0] font-medium">
            Neo4j GraphRAG
          </span>.
        </motion.p>
      </div>

      {/* Stats row */}
      <motion.div
        custom={5}
        initial="hidden"
        animate="visible"
        variants={fadeUp}
        className="relative z-10 flex flex-wrap justify-center gap-8 mt-16 pt-8 border-t border-[#2a2a3a]"
      >
        {[
          {
            value: repoCount.toLocaleString('en-IN'),
            label: 'repos analyzed',
          },
          ...stats,
        ].map((s) => (
          <div key={s.label} className="text-center">
            <div className="text-2xl font-bold font-mono text-[#f0f0ff]">
              {s.value}
            </div>
            <div className="text-xs text-[#8888aa] mt-1">
              {s.label}
            </div>
          </div>
        ))}
      </motion.div>

      {/* Development Progress & Technical Implementation */}
      <motion.div
        custom={6}
        initial="hidden"
        animate="visible"
        variants={fadeUp}
        className="relative z-10 grid grid-cols-1 md:grid-cols-3 gap-4 mt-16 max-w-6xl mx-auto w-full text-left"
      >
        {steps.map((step) => (
          <div
            key={step.title}
            className="panel p-5 md:p-6 flex flex-col gap-4"
          >
            {/* Card header */}
            <div className="flex items-center gap-2">
              <div className="w-8 h-8 rounded-full bg-[#1a1a24] flex items-center justify-center">
                {step.icon}
              </div>

              <span className="font-mono text-xs text-[#5b4dff]">
                {step.label}
              </span>
            </div>

            {/* Card title */}
            <h3 className="font-semibold text-[#f0f0ff] text-lg">
              {step.title}
            </h3>

            {/* Card content */}
            <ul className="flex flex-col gap-3">
              {step.items.map((item) => (
                <li
                  key={item}
                  className="flex items-start gap-2 text-sm text-[#8888aa] leading-relaxed"
                >
                  <span className="text-[#00d4a0] mt-0.5">•</span>
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </motion.div>

    </section>
  );
}
