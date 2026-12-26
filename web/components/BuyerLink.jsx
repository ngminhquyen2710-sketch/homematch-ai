"use client";
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { buyerHref } from '../lib/agency';

export default function BuyerLink({href,...props}) {
  return <Link {...props} href={buyerHref(href,usePathname())}/>;
}
